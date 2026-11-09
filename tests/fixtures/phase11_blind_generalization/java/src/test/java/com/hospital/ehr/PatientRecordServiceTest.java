package com.hospital.ehr;

public class PatientRecordServiceTest {
    public void testRecordEncounter() {
        PatientRecordService service = new PatientRecordService("TEST_CLINIC");
        EncounterReceipt receipt = service.recordEncounter("PAT-BLIND-001", 3);
        assert receipt != null;
        assert "PAT-BLIND-001".equals(receipt.getPatientId());
    }
}

