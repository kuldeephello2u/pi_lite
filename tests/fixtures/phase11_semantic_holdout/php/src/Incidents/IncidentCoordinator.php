<?php

declare(strict_types=1);

namespace App\Incidents;

use App\Alerts\AlertDispatcher;

class IncidentCoordinator
{
    public function __construct(
        private AlertDispatcher $dispatcher
    ) {}

    /**
     * Direct concrete invocation on AlertDispatcher::dispatchAlert.
     */
    public function reportIncident(string $incidentId, string $description): array
    {
        return $this->dispatcher->dispatchAlert($incidentId, 'CRITICAL', [
            'description' => $description,
            'source' => 'incident_coordinator',
        ]);
    }
}

