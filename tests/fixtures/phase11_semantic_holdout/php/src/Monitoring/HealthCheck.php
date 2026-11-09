<?php

declare(strict_types=1);

namespace App\Monitoring;

/**
 * Negative Control 2: HealthCheck defines dispatchAlert in unrelated monitoring context.
 */
class HealthCheck
{
    public function dispatchAlert(string $checkId = 'sys_ping'): bool
    {
        return true;
    }
}

