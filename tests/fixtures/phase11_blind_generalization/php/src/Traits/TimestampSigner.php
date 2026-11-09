<?php
declare(strict_types=1);

namespace App\Traits;

trait TimestampSigner
{
    public function signTimestamp(string $docId, int $timestamp): string
    {
        return sprintf("TS:%s:%d", $docId, $timestamp);
    }
}

