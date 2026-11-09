<?php
declare(strict_types=1);

namespace App\Printing;

class PrintSpooler
{
    public function publishDocument(string $docId, string $status): bool
    {
        // Unrelated print spooling method; negative control
        return false;
    }
}

