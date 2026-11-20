FROM golang:1.24.10-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
RUN CGO_ENABLED=0 go build -o /gateway .
FROM scratch
COPY --from=build /gateway /gateway
USER 65532
ENTRYPOINT ["/gateway"]
