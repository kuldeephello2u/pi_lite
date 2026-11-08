<?php

declare(strict_types=1);

namespace App\Facades;

use App\Services\OrderService;

class OrderFacade
{
    private static ?OrderService $instance = null;

    public static function getInstance(): OrderService
    {
        if (self::$instance === null) {
            self::$instance = new OrderService('facade_service');
        }
        return self::$instance;
    }
}

