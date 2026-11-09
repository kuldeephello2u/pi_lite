<?php
declare(strict_types=1);

namespace App\Archive;

class LegacyArchiver
{
    public function publishDocument(string $archiveId, string $status): bool
    {
        // Unrelated legacy archive routine; negative control
        return false;
    }
}

