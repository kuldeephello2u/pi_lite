package orders

import (
	"testing"
)

func TestOrderService_ProcessOrder(t *testing.T) {
	svc := NewOrderService("test_runner")
	res, err := svc.ProcessOrder("ORD-GO-100")
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	expected := "GO:ORDER:test_runner:ORD-GO-100:PROCESSED"
	if res != expected {
		t.Errorf("got %s, want %s", res, expected)
	}
}

func TestOrderService_Invariant(t *testing.T) {
	svc := NewOrderService("invariant_check")
	if svc.ServiceName != "invariant_check" {
		t.Errorf("expected invariant_check, got %s", svc.ServiceName)
	}
}

