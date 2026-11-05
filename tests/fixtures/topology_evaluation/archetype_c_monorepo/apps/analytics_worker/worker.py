import pika
import os
import json

RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")

def process_event(ch, method, properties, body):
    data = json.loads(body)
    print(f"Processed customer event: {data}")
    ch.basic_ack(delivery_tag=method.delivery_tag)

def main():
    connection = pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL))
    channel = connection.channel()
    channel.queue_declare(queue="customer_events", durable=True)
    channel.basic_consume(queue="customer_events", on_message_callback=process_event)
    print("Analytics worker waiting for customer_events...")
    channel.start_consuming()

if __name__ == "__main__":
    main()

