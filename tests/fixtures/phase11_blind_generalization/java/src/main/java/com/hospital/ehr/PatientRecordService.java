package com.hospital.ehr;

public class PatientRecordService implements IEHRConnector {
    private final String departmentId;

    public PatientRecordService() {
        this("GENERAL_PRACTICE");
    }

    public PatientRecordService(String departmentId) {
        this.departmentId = departmentId;
    }

    @Override
    public EncounterReceipt recordEncounter(String patientId, int severityScore) {
        return new EncounterReceipt("ENC-" + patientId, patientId, severityScore);
    }

    public EncounterReceipt recordEncounter(String patientId, long severityScore) {
        return new EncounterReceipt("ENC-LONG-" + patientId, patientId, (int) severityScore);
    }

    public EncounterReceipt recordEncounter(String patientId, Integer severityScore) {
        int s = (severityScore != null) ? severityScore : 0;
        return new EncounterReceipt("ENC-BOXED-" + patientId, patientId, s);
    }

    public String getDepartmentId() {
        return departmentId;
    }
}

