package main

import (
	"github.com/golang-jwt/jwt/v5"
	"testing"
	"time"
)

func TestRoomTicket(t *testing.T) {
	g := gateway{key: []byte("synthetic-key-for-unit-testing-only")}
	c := claims{RegisteredClaims: jwt.RegisteredClaims{Subject: "17", ExpiresAt: jwt.NewNumericDate(time.Now().Add(time.Minute))}, Room: "synthetic", Activity: 1, Type: "chat_subscribe"}
	sign := func() string {
		s, err := jwt.NewWithClaims(jwt.SigningMethodHS256, c).SignedString(g.key)
		if err != nil {
			t.Fatal(err)
		}
		return s
	}
	authorized := func(h hello, activity int) bool {
		_, ok := g.student(h, activity)
		return ok
	}
	token := sign()
	if !authorized(hello{c.Room, token}, 1) || authorized(hello{"other", token}, 1) || authorized(hello{c.Room, token}, 2) {
		t.Fatal("room or activity scope")
	}
	c.ExpiresAt = jwt.NewNumericDate(time.Now().Add(-time.Minute))
	if authorized(hello{c.Room, sign()}, 1) {
		t.Fatal("expired token accepted")
	}
}
