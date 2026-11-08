<?php

declare(strict_types=1);

namespace App\Processors;

interface OrderReceiverInterface
{
    public function processOrder(string $orderId, array $payload = []): array;
}

class PaymentProcessor
{
    private OrderReceiverInterface $receiver;

    public function __construct(OrderReceiverInterface $receiver)
    {
        $this->receiver = $receiver;
    }

    /**
     * Indirect dispatch through interface OrderReceiverInterface.
     */
    public function completePayment(string $orderId): array
    {
        return $this->receiver->processOrder($orderId, ['paid' => true]);
    }
}

