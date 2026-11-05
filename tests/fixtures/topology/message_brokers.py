"""Message broker test fixture with positive and negative cases."""

# Positive 1: Kafka producer send
kafka_producer.send("telemetry-events", b"data")
producer.produce("order-events", key="order1", value=b"val")

# Positive 2: Kafka consumer subscribe
kafka_consumer.subscribe(["telemetry-events"])

# Positive 3: RabbitMQ basic_publish
channel.basic_publish(exchange="events", routing_key="order-tasks", body=b"data")

# Positive 4: RabbitMQ basic_consume
channel.basic_consume(queue="order-tasks", on_message_callback=callback)

# Positive 5: Redis publish and subscribe
redis_client.publish("live-quotes", "payload")
pubsub.subscribe("live-quotes")

# --- NEGATIVE CASES (Must NEVER be recognized as broker topics) ---

# Negative 1: Raw socket methods
socket.send("error")
client_socket.sendall(b"status")

# Negative 2: HTTP helper functions
send_json(self, {"GROQ_API_KEY": "xxx", "latency_ms": 120})
send_error(500, "Internal Server Error")
send_response(200)

# Negative 3: Process and signal calls
proc.send_signal(15)

# Negative 4: Logging and dictionary lookups
logger.error("Database connection failed")
metrics.get("latency_ms", 0)
os.environ.get("OPTION_CHAIN_KEY")
