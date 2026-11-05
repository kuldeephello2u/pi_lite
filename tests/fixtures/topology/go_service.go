package main

import (
	"log"
	"net/http"

	"github.com/gin-gonic/gin"
)

type MyCache struct{}

func (c *MyCache) GET(k string) string { return "" }

func main() {
	// Positive 1: Standard net/http HandleFunc
	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {})

	// Positive 2: Standard net/http Handle
	http.Handle("/metrics", http.NotFoundHandler())

	// Positive 3: Gin GET route (with gin context)
	r := gin.Default()
	r.GET("/api/ping", func(c *gin.Context) {})

	// Positive 4: Gin POST route (with gin context)
	r.POST("/api/submit", func(c *gin.Context) {})

	// Negative 1: Ordinary method calls
	log.Printf("Listening on :8080")
	conn.Write([]byte("send"))

	// Negative 2: Unrelated object with GET method (e.g. cache)
	cache := &MyCache{}
	cache.GET("/unrelated/cache/key")
}
