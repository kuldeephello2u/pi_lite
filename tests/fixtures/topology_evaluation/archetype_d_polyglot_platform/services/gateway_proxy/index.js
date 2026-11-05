const express = require("express");
const app = express();
const port = process.env.PORT || 8080;

app.use(express.json());

app.get("/health", (req, res) => {
  res.json({ status: "healthy", service: "gateway_proxy" });
});

app.post("/api/checkout", (req, res) => {
  const { customer_id, items, total } = req.body;
  res.status(202).json({ status: "accepted", order_id: "chk_101" });
});

app.listen(port, () => {
  console.log(`Gateway proxy running on port ${port}`);
});

