package com.hospital.ehr;

public class ClinicalEncounterController {
    private final PatientRecordService patientRecordService;

    public ClinicalEncounterController(PatientRecordService patientRecordService) {
        this.patientRecordService = patientRecordService;
    }

    public EncounterReceipt submitEncounter(String patientId, int severityScore) {
        return patientRecordService.recordEncounter(patientId, severityScore);
    }
}

