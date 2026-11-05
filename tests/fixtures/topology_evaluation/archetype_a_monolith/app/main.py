from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel

app = FastAPI(title="Monolith E-Commerce API", version="1.0.0")

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/users")
def list_users():
    return [{"id": 1, "username": "alice"}]

@app.post("/users")
def create_user():
    return {"id": 1, "created": True}

@app.get("/products")
def list_products():
    return [{"id": 101, "name": "Laptop"}]

@app.get("/orders")
def list_orders():
    return [{"id": 1001, "total": 99.99}]

@app.post("/orders")
def create_order():
    return {"id": 1001, "status": "created"}

