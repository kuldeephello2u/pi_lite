import test from "node:test";
import assert from "node:assert/strict";
import { DatabaseClient } from "../src/client.js";

test("DatabaseClient.executeQuery runs successfully", () => {
  const client = new DatabaseClient("postgres://test:5432/testdb");
  const res = client.executeQuery("SELECT * FROM users");
  assert.equal(res.status, "SUCCESS");
  assert.equal(res.query, "SELECT * FROM users");
});

