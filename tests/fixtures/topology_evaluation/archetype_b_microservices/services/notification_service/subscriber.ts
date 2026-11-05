import { Kafka } from "kafkajs";

const kafka = new Kafka({ clientId: "notification-service", brokers: ["kafka:9092"] });
const consumer = kafka.consumer({ groupId: "notification-dispatchers" });

export async function startNotificationConsumer() {
  await consumer.connect();
  await consumer.subscribe({ topic: "orders.created", fromBeginning: true });
}

