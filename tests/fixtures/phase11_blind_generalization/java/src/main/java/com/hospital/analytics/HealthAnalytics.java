package com.hospital.analytics;

import com.hospital.ehr.EncounterReceipt;

/**
 * Negative control: HealthAnalytics defines recordEncounter in unrelated package com.hospital.analytics.
 */
public class HealthAnalytics {
    public EncounterReceipt recordEncounter(String patientId, int severityScore) {
        return new EncounterReceipt("ANALYTICS-" + patientId, patientId, severityScore);
    }
}

