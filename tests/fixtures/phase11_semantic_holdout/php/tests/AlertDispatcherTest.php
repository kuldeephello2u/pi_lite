<?php

declare(strict_types=1);

namespace Tests;

use App\Alerts\AlertDispatcher;

class AlertDispatcherTest
{
    public function testDispatchAlert(): void
    {
        $dispatcher = new AlertDispatcher('test_channel');
        $result = $dispatcher->dispatchAlert('ALERT-101', 'CRITICAL', ['env' => 'staging']);
        assert($result['status'] === 'DISPATCHED');
        assert($result['alert_id'] === 'ALERT-101');
    }

    public function testChannelInvariant(): void
    {
        $dispatcher = new AlertDispatcher();
        assert($dispatcher->getChannel() === 'security_soc');
    }
}

