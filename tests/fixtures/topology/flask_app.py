"""Flask test fixture with positive and negative cases."""
from flask import Flask, Blueprint

app = Flask(__name__)
bp = Blueprint("api_v1", __name__)

# Positive 1: Standard route with default GET
@app.route("/hello")
def hello():
    return "Hello World"

# Positive 2: Route with list methods
@app.route("/login", methods=["POST"])
def login():
    return "Login"

# Positive 3: Route with multiple list methods
@app.route("/data", methods=["GET", "POST"])
def data():
    return "Data"

# Positive 4: Blueprint route with tuple methods
@bp.route("/blueprint", methods=("GET", "DELETE"))
def blueprint_endpoint():
    return "Blueprint"

# Positive 5: Shortcut decorators
@app.get("/quick-get")
def quick_get():
    return "Quick"

@app.post("/quick-post")
def quick_post():
    return "Quick Post"

# Negative 1: Lifecycle hook
@app.before_request
def before():
    pass

# Negative 2: Error handler
@bp.errorhandler(404)
def not_found(e):
    return "Not Found", 404
