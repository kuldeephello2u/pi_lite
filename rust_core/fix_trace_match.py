import re
with open("src/engine/analysis/trace_engine.rs", "r") as f:
    content = f.read()

content = re.sub(
    r'match engine\.state\.index\.get\((source|target)\) \{\s*Some\(&([a-z]+)\) => \2,',
    r'match engine.state.index.get(\1).map(|r| *r) {\n            Some(\2) => \2,',
    content
)

with open("src/engine/analysis/trace_engine.rs", "w") as f:
    f.write(content)
