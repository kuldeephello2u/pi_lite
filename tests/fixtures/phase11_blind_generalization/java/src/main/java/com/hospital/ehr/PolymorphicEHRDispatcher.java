package com.hospital.ehr;

public class PolymorphicEHRDispatcher {
    private final IEHRConnector connector;

    public PolymorphicEHRDispatcher(IEHRConnector connector) {
        this.connector = connector;
    }

    public EncounterReceipt dispatchEncounter(String patientId, int severityScore) {
        return connector.recordEncounter(patientId, severityScore);
    }
}

