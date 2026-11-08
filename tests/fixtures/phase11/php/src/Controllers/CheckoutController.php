<?php

declare(strict_types=1);

namespace App\Controllers;

use App\Services\OrderService;

class CheckoutController
{
    private OrderService $orderService;

    public function __construct(?OrderService $orderService = null)
    {
        $this->orderService = $orderService ?? new OrderService();
    }

    /**
     * Direct method invocation on OrderService::processOrder.
     */
    public function handleCheckout(string $orderId): array
    {
        // Direct call target
        return $this->orderService->processOrder($orderId, ['source' => 'web']);
    }
}

