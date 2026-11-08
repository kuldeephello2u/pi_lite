<?php

declare(strict_types=1);

namespace Tests;

use App\Services\OrderService;

class OrderServiceTest
{
    public function testProcessOrder(): void
    {
        $service = new OrderService('test_service');
        $result = $service->processOrder('ORD-PHP-1', ['items' => 5]);
        assert($result['status'] === 'PROCESSED');
        assert($result['order_id'] === 'ORD-PHP-1');
    }

    public function testInvariant(): void
    {
        $service = new OrderService();
        assert($service->getServiceName() === 'php_primary_service');
    }
}

