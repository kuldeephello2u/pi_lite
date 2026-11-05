package main

import (
	"database/sql"
	_ "github.com/go-sql-driver/mysql"
)

func InitDB() (*sql.DB, error) {
	dsn := "pay_user:pay_pass@tcp(payments-db:3306)/payments_db"
	return sql.Open("mysql", dsn)
}

