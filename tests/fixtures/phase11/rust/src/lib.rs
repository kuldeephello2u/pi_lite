//! Rust fixture library root and public surface re-export.

pub mod order_service;
pub mod checkout_controller;
pub mod payment_processor;
pub mod audit_logger;
pub mod dynamic_dispatcher;

pub use order_service::OrderService;

