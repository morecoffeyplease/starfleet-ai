export function assertValidGraphQL(query, source = "GraphQL operation") {
  const tokens = [];
  const delimiters = [];
  const pairs = new Map([["{", "}"], ["(", ")"], ["[", "]"]]);
  const closers = new Set(pairs.values());

  for (let index = 0; index < query.length;) {
    const character = query[index];
    if (/\s/.test(character) || character === ",") {
      index += 1;
      continue;
    }
    if (character === "#") {
      while (index < query.length && query[index] !== "\n") index += 1;
      continue;
    }
    if (character === '"') {
      const blockString = query.startsWith('"""', index);
      index += blockString ? 3 : 1;
      let closed = false;
      while (index < query.length) {
        if (query[index] === "\\") {
          index += 2;
          continue;
        }
        if (blockString ? query.startsWith('"""', index) : query[index] === '"') {
          index += blockString ? 3 : 1;
          closed = true;
          break;
        }
        index += 1;
      }
      if (!closed) throw new Error(`${source}: unterminated GraphQL string.`);
      continue;
    }
    if (character === "$") {
      const match = query.slice(index + 1).match(/^[_A-Za-z][_0-9A-Za-z]*/);
      if (!match) throw new Error(`${source}: invalid GraphQL variable at character ${index}.`);
      tokens.push({ kind: "variable", value: match[0] });
      index += match[0].length + 1;
      continue;
    }
    if (/[A-Za-z_]/.test(character)) {
      const match = query.slice(index).match(/^[_A-Za-z][_0-9A-Za-z]*/)[0];
      tokens.push({ kind: "name", value: match });
      index += match.length;
      continue;
    }
    if (pairs.has(character)) {
      delimiters.push({ expected: pairs.get(character), character, index });
      tokens.push({ kind: "punctuation", value: character });
      index += 1;
      continue;
    }
    if (closers.has(character)) {
      const open = delimiters.pop();
      if (!open || open.expected !== character) {
        throw new Error(`${source}: unexpected '${character}' at character ${index}.`);
      }
      tokens.push({ kind: "punctuation", value: character });
      index += 1;
      continue;
    }
    if ("!:=@|&".includes(character)) tokens.push({ kind: "punctuation", value: character });
    index += 1;
  }

  if (delimiters.length) {
    const open = delimiters.at(-1);
    throw new Error(`${source}: unbalanced '${open.character}' at character ${open.index}; expected '${open.expected}'.`);
  }

  const operation = tokens[0]?.value;
  if (operation !== "query" && operation !== "mutation") {
    throw new Error(`${source}: expected a named GraphQL query or mutation.`);
  }
  const selectionStart = tokens.findIndex((token) => token.value === "{");
  if (selectionStart < 0) throw new Error(`${source}: missing GraphQL selection set.`);
  const header = tokens.slice(0, selectionStart);
  const declarations = new Set();
  const declarationIndexes = new Set();
  for (let index = 0; index < header.length - 1; index += 1) {
    if (header[index].kind === "variable" && header[index + 1].value === ":") {
      const name = header[index].value;
      if (declarations.has(name)) throw new Error(`${source}: variable $${name} is declared more than once.`);
      declarations.add(name);
      declarationIndexes.add(index);
    }
  }

  const used = new Set();
  for (let index = 0; index < tokens.length; index += 1) {
    const token = tokens[index];
    if (token.kind === "variable" && !declarationIndexes.has(index)) used.add(token.value);
  }
  for (const name of used) {
    if (!declarations.has(name)) throw new Error(`${source}: variable $${name} is used but not declared.`);
  }
  for (const name of declarations) {
    if (!used.has(name)) throw new Error(`${source}: variable $${name} is declared but not used.`);
  }
}
