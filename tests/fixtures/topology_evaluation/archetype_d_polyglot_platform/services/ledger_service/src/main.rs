use axum::{routing::post, Json, Router};
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;

#[derive(Deserialize, Serialize)]
struct LedgerEntry {
    account_id: String,
    amount: f64,
}

async fn create_entry(Json(payload): Json<LedgerEntry>) -> Json<serde_json::Value> {
    let db_url = "postgres://ledger_user:ledger_pass@postgres-ledger:5432/ledger_db";
    let _ = db_url;
    Json(serde_json::json!({ "status": "recorded", "account": payload.account_id }))
}

async fn start_consumer(channel: &lapin::Channel) {
    // Consume invoice events from RabbitMQ
    channel.basic_consume(
        queue = "invoices.issued",
        consumer_tag = "ledger_consumer",
        options = lapin::options::BasicConsumeOptions::default(),
        table = lapin::types::FieldTable::default(),
    ).await.unwrap();
}

#[tokio::main]
async fn main() {
    let app = Router::new()
        .route("/ledger/entries", post(create_entry));

    let addr = SocketAddr::from(([0, 0, 0, 0], 9000));
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}

