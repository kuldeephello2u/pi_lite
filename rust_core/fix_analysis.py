import glob
import re

for f in glob.glob("src/engine/analysis/*.rs"):
    with open(f, "r") as file:
        content = file.read()
    
    # Symbols
    content = re.sub(r'\bengine\.symbols\b', 'engine.state.symbols', content)
    content = re.sub(r'\bgraph\.symbols\b', 'graph.state.symbols', content)
    content = re.sub(r'\bself\.symbols\b', 'self.state.symbols', content)
    
    # Index
    content = re.sub(r'\bengine\.index\b', 'engine.state.index', content)
    content = re.sub(r'\bgraph\.index\b', 'graph.state.index', content)
    content = re.sub(r'\bself\.index\b', 'self.state.index', content)
    
    # Graph
    content = re.sub(r'\bengine\.graph\b', '(*engine.state.graph.read())', content)
    content = re.sub(r'\bgraph\.graph\b', '(*graph.state.graph.read())', content)
    content = re.sub(r'\bself\.graph\b', 'self.state.graph.read()', content)
    
    # DashMap fix for values()
    content = re.sub(r'\bgraph\.state\.symbols\.values\(\)', 'graph.state.symbols.iter().map(|r| r.value().clone()).collect::<Vec<_>>()', content)
    content = re.sub(r'\bself\.state\.symbols\.values\(\)', 'self.state.symbols.iter().map(|r| r.value().clone()).collect::<Vec<_>>()', content)
    
    # DashMap get matching fix
    content = re.sub(r'if let Some\(&([a-zA-Z0-9_]+)\) = ([a-zA-Z0-9_\.]+)\.state\.index\.get\(([^)]+)\)', r'if let Some(\1) = \2.state.index.get(\3).map(|r| *r)', content)
    
    # Version
    content = re.sub(r'\bgraph\.version\b', 'graph.state.global_version.load(std::sync::atomic::Ordering::Relaxed)', content)
    
    with open(f, "w") as file:
        file.write(content)

