<?php

declare(strict_types=1);

namespace App\Facades;

use App\Alerts\AlertDispatcher;

class AlertFacade
{
    private static ?AlertDispatcher $instance = null;

    public static function getDispatcher(): AlertDispatcher
    {
        if (self::$instance === null) {
            self::$instance = new AlertDispatcher('facade_channel');
        }
        return self::$instance;
    }
}

