class DynamicDispatcher:
    def invoke(self, target, sku, qty): return getattr(target, 'reserve_stock')(sku, qty)
