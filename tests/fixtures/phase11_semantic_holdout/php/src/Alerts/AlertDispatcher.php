<?php

declare(strict_types=1);

namespace App\Alerts;

class AlertDispatcher
{
    private string $channel;

    public function __construct(string $channel = 'security_soc')
    {
        $this->channel = $channel;
    }

    /**
     * Target method for PHP semantic holdout evaluation.
     */
    public function dispatchAlert(string $alertId, string $severity, array $context = []): array
    {
        return [
            'status' => 'DISPATCHED',
            'alert_id' => $alertId,
            'severity' => $severity,
            'channel' => $this->channel,
            'context' => $context,
        ];
    }

    public function getChannel(): string
    {
        return $this->channel;
    }
}

