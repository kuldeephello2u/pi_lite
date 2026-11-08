namespace Holdout.Tests;
using Holdout.Services;
public class InventoryTests { public void TestReserve() { if (!new InventoryService().ReserveStock("A", 1)) throw new System.Exception(); } }
