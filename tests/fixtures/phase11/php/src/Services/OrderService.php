<?php

declare(strict_types=1);

namespace App\Services;

class OrderService
{
    private string $serviceName;

    public function __construct(string $serviceName = 'php_primary_service')
    {
        $this->serviceName = $serviceName;
    }

    /**
     * Target method for PHP semantic dependency analysis.
     */
    public function processOrder(string $orderId, array $payload = []): array
    {
        return [
            'status' => 'PROCESSED',
            'order_id' => $orderId,
            'service' => $this->serviceName,
            'items' => $payload['items'] ?? 1,
        ];
    }

    public function getServiceName(): string
    {
        return $this->serviceName;
    }
}

