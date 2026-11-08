import test from "node:test";
import assert from "node:assert/strict";
import { EmailTransport } from "../src/transports/emailTransport.js";
import { AlertController } from "../src/controllers/alertController.js";
import { NotificationGateway, executeOverriddenGateway } from "../src/gateways/notificationGateway.js";
import { DelegatingNotifier } from "../src/services/delegatingNotifier.js";

test("EmailTransport.dispatchNotification dispatches successfully", () => {
  const transport = new EmailTransport("test_runner@example.com");
  const res = transport.dispatchNotification("NOTIF-1", { recipient: "user@example.com" });
  assert.equal(res.status, "DISPATCHED");
  assert.equal(res.channel, "email");
  assert.equal(res.sender, "test_runner@example.com");
  assert.equal(res.recipient, "user@example.com");
});

test("AlertController sends alerts via EmailTransport", () => {
  const ctrl = new AlertController();
  const res1 = ctrl.sendUrgentAlert("ALT-100", "Disk full");
  assert.equal(res1.status, "DISPATCHED");

  const res2 = ctrl.sendConstantBracketAlert("ALT-101", "Memory high");
  assert.equal(res2.status, "DISPATCHED");
});

test("NotificationGateway defaults to EmailTransport and can be overridden", () => {
  const defaultGateway = new NotificationGateway();
  const resDefault = defaultGateway.dispatchGateway("DEFAULT-1");
  assert.equal(resDefault.channel, "email");

  const resOverridden = executeOverriddenGateway("OVERRIDE-1");
  assert.equal(resOverridden.channel, "sms");
});

test("DelegatingNotifier extends EmailTransport and calls super", () => {
  const notifier = new DelegatingNotifier("[URGENT]");
  const res = notifier.dispatchNotification("DEL-1", { subject: "Backup failed" });
  assert.equal(res.status, "DISPATCHED");
  assert.equal(res.channel, "email");
  assert.equal(res.recipient, "admin@example.com");
});
