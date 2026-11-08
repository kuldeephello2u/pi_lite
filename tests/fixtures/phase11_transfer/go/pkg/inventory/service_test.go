package inventory
import "testing"
func TestReserveStock(t *testing.T) {
    s := &InventoryService{}
    if s.ReserveStock("X", 1) != "X" { t.Fail() }
}
