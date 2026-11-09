<?php

declare(strict_types=1);

namespace App\Distribution;

interface AlertReceiverInterface
{
    public function dispatchAlert(string $alertId, string $severity, array $context = []): array;
}

class BroadcastManager
{
    public function __construct(
        private AlertReceiverInterface $receiver
    ) {}

    /**
     * Polymorphic indirect dispatch through AlertReceiverInterface.
     */
    public function broadcastAlert(string $alertId): array
    {
        return $this->receiver->dispatchAlert($alertId, 'HIGH', [
            'broadcast' => true,
        ]);
    }
}

