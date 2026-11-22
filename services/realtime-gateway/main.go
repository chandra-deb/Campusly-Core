// A room subscriber has no database connection and receives metadata only.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/gorilla/websocket"
	"github.com/redis/go-redis/v9"
)

type claims struct {
	jwt.RegisteredClaims
	Room     string
	Activity int
	Type     string
}
type hello struct{ Room, Token string }

var overflowDisconnects atomic.Uint64

type gateway struct {
	redis *redis.Client
	key   []byte
}

func (g gateway) student(h hello, activity int) (string, bool) {
	var c claims
	_, err := jwt.ParseWithClaims(h.Token, &c, func(t *jwt.Token) (any, error) { return g.key, nil },
		jwt.WithValidMethods([]string{"HS256"}), jwt.WithExpirationRequired())
	student, e := strconv.Atoi(c.Subject)
	return c.Subject, err == nil && e == nil && student > 0 && c.Activity == activity && c.Room == h.Room && c.Room != "" && c.Type == "chat_subscribe"
}
func subscriptionCheck(ctx context.Context, url string, h hello, message string) int {
	payload := map[string]string{"room": h.Room, "token": h.Token}
	if message != "" {
		payload["private_message_id"] = message
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return 0
	}
	checkCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(checkCtx, "POST", url, bytes.NewReader(body))
	if err != nil {
		return 0
	}
	req.Header.Set("Content-Type", "application/json")
	client := http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := client.Do(req)
	if err != nil {
		return 0
	}
	defer resp.Body.Close()
	return resp.StatusCode
}

func (g gateway) serve(w http.ResponseWriter, r *http.Request) {
	activity, err := strconv.Atoi(r.PathValue("id"))
	if err != nil {
		http.NotFound(w, r)
		return
	}
	upgrader := websocket.Upgrader{HandshakeTimeout: 5 * time.Second}
	ws, err := upgrader.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer ws.Close()
	ws.SetReadLimit(4096)
	ws.SetReadDeadline(time.Now().Add(5 * time.Second))
	var h hello
	err = ws.ReadJSON(&h)
	student, valid := g.student(h, activity)
	if err != nil || !valid {
		ws.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(1008, "subscription denied"), time.Now().Add(time.Second))
		return
	}
	ctx, cancel := context.WithCancel(r.Context())
	defer cancel()
	privateChannel := "chat.private." + h.Room + "." + student
	sub := g.redis.Subscribe(ctx, "chat.room."+h.Room, privateChannel)
	defer sub.Close()
	for i := 0; i < 2; i++ {
		ack, err := sub.ReceiveTimeout(ctx, 5*time.Second)
		if _, ok := ack.(*redis.Subscription); err != nil || !ok {
			return
		}
	}
	checkURL := os.Getenv("CHAT_ADMISSION_URL") + strings.TrimSuffix(r.URL.Path, "/ws") + "/subscription-check"
	if subscriptionCheck(ctx, checkURL, h, "") != 204 {
		return
	}
	ws.SetWriteDeadline(time.Now().Add(5 * time.Second))
	if ws.WriteJSON(map[string]string{"type": "ready"}) != nil {
		return
	}
	ws.SetReadDeadline(time.Now().Add(40 * time.Second))
	ws.SetPongHandler(func(string) error { return ws.SetReadDeadline(time.Now().Add(40 * time.Second)) })
	go func() { defer cancel(); ws.ReadMessage() }()
	queue := make(chan *redis.Message, 64)
	go func() {
		defer cancel()
		for {
			frame, err := sub.Receive(ctx)
			if err != nil {
				return
			}
			msg, ok := frame.(*redis.Message)
			if !ok {
				return
			}
			select {
			case queue <- msg:
			default:
				log.Printf("socket queue overflow, total %d", overflowDisconnects.Add(1))
				return
			}
		}
	}()
	heartbeat := time.NewTicker(10 * time.Second)
	defer heartbeat.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-heartbeat.C:
			if ws.WriteControl(websocket.PingMessage, nil, time.Now().Add(5*time.Second)) != nil {
				return
			}
		case msg := <-queue:
			var event struct {
				Kind   string `json:"event_type"`
				Entity string `json:"entity_id"`
			}
			data := []byte(msg.Payload)
			if json.Unmarshal(data, &event) != nil {
				return
			}
			if msg.Channel == privateChannel {
				if event.Kind != "chat.private.created" || event.Entity == "" {
					return
				}
				status := subscriptionCheck(ctx, checkURL, h, event.Entity)
				if status == 404 {
					continue
				}
				if status != 204 {
					return
				}
			} else if event.Kind == "chat.private.created" {
				return
			}
			ws.SetWriteDeadline(time.Now().Add(5 * time.Second))
			if ws.WriteMessage(websocket.TextMessage, data) != nil {
				return
			}
			if event.Kind == "chat.room.deleted" {
				ws.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(1000, ""), time.Now().Add(time.Second))
				return
			}
		}
	}
}
func main() {
	opts, err := redis.ParseURL(os.Getenv("REDIS_URL"))
	if err != nil {
		log.Fatal("invalid Redis configuration")
	}
	key := []byte(os.Getenv("CHAT_SUBSCRIBE_KEY"))
	if len(key) < 32 {
		log.Fatal("subscription key must be at least 32 bytes")
	}
	g := gateway{redis.NewClient(opts), key}
	defer g.redis.Close()
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/activities/{id}/discussion/ws", g.serve)
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), time.Second)
		defer cancel()
		if g.redis.Ping(ctx).Err() != nil {
			http.Error(w, "Redis unavailable", 503)
			return
		}
		w.Write([]byte("ok"))
	})
	addr := os.Getenv("GATEWAY_ADDR")
	if addr == "" {
		addr = "127.0.0.1:8081"
	}
	server := http.Server{Addr: addr, Handler: mux, ReadHeaderTimeout: 5 * time.Second}
	if err := server.ListenAndServe(); !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}
