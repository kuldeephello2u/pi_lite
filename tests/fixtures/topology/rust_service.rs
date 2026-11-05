use actix_web::{get, post, route, HttpResponse, Responder};
use axum::{routing::get as axum_get, routing::post as axum_post, Router};

// Positive 1: Standard Actix macro get
#[get("/health")]
async fn health_check() -> impl Responder {
    HttpResponse::Ok().body("OK")
}

// Positive 2: Standard Actix macro post
#[post("/submit")]
async fn submit_data() -> impl Responder {
    HttpResponse::Ok().body("Submitted")
}

// Positive 3: Standard Actix route attribute with method
#[route("/custom", method = "GET")]
async fn custom_route() -> impl Responder {
    HttpResponse::Ok().body("Custom")
}

pub fn create_router() -> Router {
    // Positive 4: Axum route get
    Router::new()
        .route("/users", axum_get(get_users))
        // Positive 5: Axum route post
        .route("/orders", axum_post(create_order))
}

// Negative 1: Commented out route
// .route("/commented_out", get(handler))

// Negative 2: Ordinary string literal
fn helper() {
    let _path = "/not/a/route";
    println!("status: running");
}
