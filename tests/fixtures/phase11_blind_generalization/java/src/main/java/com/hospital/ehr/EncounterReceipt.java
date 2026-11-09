package com.hospital.ehr;

public class EncounterReceipt {
    private final String receiptId;
    private final String patientId;
    private final int severity;

    public EncounterReceipt(String receiptId, String patientId, int severity) {
        this.receiptId = receiptId;
        this.patientId = patientId;
        this.severity = severity;
    }

    public String getReceiptId() {
        return receiptId;
    }

    public String getPatientId() {
        return patientId;
    }

    public int getSeverity() {
        return severity;
    }
}

