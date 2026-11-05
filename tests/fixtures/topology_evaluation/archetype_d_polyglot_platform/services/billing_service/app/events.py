import json
import pika

def publish_invoice_issued(invoice_id: int, customer_id: str, amount: float):
    parameters = pika.ConnectionParameters(host="rabbitmq")
    connection = pika.BlockingConnection(parameters)
    channel = connection.channel()
    channel.queue_declare(queue="invoices.issued", durable=True)

    payload = json.dumps({"invoice_id": invoice_id, "customer_id": customer_id, "amount": amount})
    channel.basic_publish(
        exchange="",
        routing_key="invoices.issued",
        body=payload.encode("utf-8"),
    )
    connection.close()

