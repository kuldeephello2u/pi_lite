import express from "express";

const app = express();

app.get("/notifications", (req, res) => {
  res.json({ notifications: [] });
});

export default app;

