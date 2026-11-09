package com.hospital.ehr;

public class EHRFacade {
    private final PatientRecordService patientRecordService = new PatientRecordService("EMERGENCY");

    public PatientRecordService getPatientRecordService() {
        return patientRecordService;
    }
}

