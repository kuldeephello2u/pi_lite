package main

import (
	"net/http"
	"github.com/gin-gonic/gin"
)

func SetupRouter() *gin.Engine {
	r := gin.Default()
	r.POST("/payments/charge", func(c *gin.Context) {
		c.JSON(http.StatusOK, gin.H{"status": "charged"})
	})
	return r
}

func main() {
	r := SetupRouter()
	r.Run(":8081")
}

