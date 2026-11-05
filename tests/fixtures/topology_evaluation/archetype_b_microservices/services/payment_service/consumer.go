package main

import (
	"log"
	"github.com/segmentio/kafka-go"
)

func StartPaymentConsumer() {
	reader := kafka.NewReader(kafka.ReaderConfig{
		Brokers: []string{"kafka:9092"},
		Topic:   "orders.created",
		GroupID: "payment-workers",
	})
	defer reader.Close()

	log.Println("Payment consumer listening on orders.created")
}

