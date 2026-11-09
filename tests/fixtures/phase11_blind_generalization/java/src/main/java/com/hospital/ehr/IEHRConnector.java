package com.hospital.ehr;

public interface IEHRConnector {
    EncounterReceipt recordEncounter(String patientId, int severityScore);
}

