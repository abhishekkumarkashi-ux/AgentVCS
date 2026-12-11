# JavaScript and TypeScript AST Analysis

JavaScript, JSX, TypeScript, and TSX parsing is implemented in `server/analysis/js_ts_ast.py` using Tree-sitter (`tree-sitter`, `tree-sitter-javascript`, and `tree-sitter-typescript`).

## Extracted Information

1. **Symbols & Types**:
   - Named/exported functions, arrow/const declarations, classes, TypeScript `interface` declarations, and `type` aliases (including field signatures).
   - React/UI component heuristics (capitalized function/const symbols).
2. **Module Relationships**:
   - ES static `import`, `import type`, named imports, aliases, and namespace imports (`import * as ...`).
   - Re-exports (`export { x } from "./y"` and `export * from "./y"`).
   - CommonJS `require("...")` string literals.
   - Index/extension resolution order: `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`, plus `/index.*` and ESM `.js` -> `.ts`/`.tsx` fallback.
   - Static asset imports (e.g., `.css`, `.svg`, `.png`) are ignored as non-code dependencies rather than reported as missing code modules.
3. **JSX/TSX Component Usage**:
   - Custom capitalized JSX tags (`<TaskPriorityBadge />`) linked to imported component files (`component_usage`).
4. **HTTP API Consumer Detection**:
   - Inspects `fetch(...)`, `*.fetch(...)`, `request(...)`, `axios(...)`, and `axios.<method>(...)`.
   - Extracts HTTP method (`GET` default or explicit `method` option / helper method), normalized endpoint pattern (`/api/tasks/99` -> `/api/tasks/{param}`, query template stripping), request body keys when object literals are passed statically, and confidence (`0.95` static literal, `0.8` template URL).

## Safety & Parser Limitations

- Source files are never executed or evaluated in Node/V8.
- Syntax errors set `syntax_error` metadata and record analysis warnings without halting repository scanning.
- Dynamic module specifiers, runtime aliases configured only in bundler configs (`tsconfig` custom path aliases outside relative paths, Webpack virtual modules), and runtime-computed base URLs are marked unresolved rather than guessed.
