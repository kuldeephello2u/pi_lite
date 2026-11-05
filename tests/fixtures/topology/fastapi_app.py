"""FastAPI test fixture with positive and negative cases."""
from fastapi import FastAPI, APIRouter
import functools

app = FastAPI()
api_router = APIRouter()

# Positive 1: Standard app.get
@app.get("/items/{item_id}")
def read_item(item_id: int):
    return {"item_id": item_id}

# Positive 2: Standard app.post
@app.post("/items")
def create_item(payload: dict):
    return payload

# Positive 3: APIRouter put
@api_router.put("/users/{user_id}")
def update_user(user_id: int):
    return {"user_id": user_id}

# Positive 4: Multiline decorator with line breaks
@app.delete(
    "/items/{item_id}",
    status_code=204,
)
def delete_item(item_id: int):
    return None

# Positive 5: api_route with explicit methods
@app.api_route("/custom-endpoint", methods=["GET", "POST"])
def custom_endpoint():
    return {"status": "ok"}

# Negative 1: Non-route decorator
@functools.lru_cache(maxsize=128)
def helper_calculation(x: int) -> int:
    return x * 2

# Negative 2: Mock decorator that looks like a route but is unrelated
def mock_decorator(path: str):
    def wrapper(fn):
        return fn
    return wrapper

@mock_decorator("/not/a/real/route")
def internal_fn():
    pass
