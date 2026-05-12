#!/bin/bash
# PI Lite Architecture Enforcement Tool

set -e

echo "🔍 Checking domain dependency rules..."

# 1. Reputation -> Governance (Illegal)
if grep -R "use crate::engine::governance" src/engine/reputation; then
  echo "❌ Illegal dependency: reputation -> governance"
  exit 1
fi

# 2. Economics -> Governance (Illegal)
if grep -R "use crate::engine::governance" src/engine/economics; then
  echo "❌ Illegal dependency: economics -> governance"
  exit 1
fi

# 3. Policy -> Infra (Illegal)
if grep -R "use crate::engine::infra" src/engine/policy; then
  echo "❌ Illegal dependency: policy -> infra"
  exit 1
fi

echo "✅ All dependency rules verified."
