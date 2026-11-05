const express = require("express");
const app = express();

app.use(express.json());

app.get("/health", (req, res) => {
  res.json({ status: "healthy" });
});

app.post("/auth/login", (req, res) => {
  res.json({ token: "session-token" });
});

app.get("/customers", (req, res) => {
  res.json({ customers: [] });
});

app.post("/customers", (req, res) => {
  res.status(201).json({ id: 1, created: true });
});

app.listen(4000, () => {
  console.log("Customer API listening on port 4000");
});

