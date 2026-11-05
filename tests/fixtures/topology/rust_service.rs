use axum::{routing::get, routing::post, Router};
use actix_web::{get as actix_get, post as actix_post, HttpResponse, Responder};

// Positive 1: Actix macro get
#[actix_get("/health")]
async fn health_check() -> impl Responder {
    HttpResponse::Ok().body("OK")
}

// Positive 2: Actix macro post
#[actix_post("/submit")]
async fn submit_data() -> impl Responder {
    HttpResponse::Ok().body("Submitted")
}

pub fn create_router() -> Router {
    // Positive 3: Axum route get
    Router::new()
        .route("/users", get(get_users))
        // Positive 4: Axum route post
        .route("/orders", post(create_order))
}

// Negative 1: Commented out route
// .route("/commented_out", get(handler))

// Negative 2: Ordinary string literal
fn helper() {
    let _path = "/not/a/route";
    println!("status: running");
}
