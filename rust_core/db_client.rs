fn get_order() {
    sqlx::query!("SELECT price FROM orders").fetch_one(&pool).await?;
}
