# Topology Mapping

Pi Lite maps codebases as a semantic directed graph.

## Node Types
- **Symbol**: Functions, Classes, Structs, Enums.
- **File**: Source code files.
- **Module**: Logical groupings of symbols.

## Edge Types
- **Call**: A symbol calling another symbol.
- **Import**: A file or module importing another.
- **BelongsTo**: Structural hierarchy (e.g., function belongs to file).
