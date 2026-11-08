//! Metrics collector with same-name dispatch_event method.

pub struct MetricCollector {
    pub count: usize,
}

impl MetricCollector {
    pub fn new() -> Self {
        Self { count: 0 }
    }

    pub fn dispatch_event(&mut self, metric_name: &str) -> usize {
        // Negative control: unrelated method on MetricCollector
        self.count += metric_name.len();
        self.count
    }
}
