import { githubSchema } from "./github-schema.mjs";

function tokenize(query, source) {
  const tokens = [];
  for (let index = 0; index < query.length;) {
    const character = query[index];
    if (/\s/.test(character) || character === ",") { index += 1; continue; }
    if (character === "#") { while (index < query.length && query[index] !== "\n") index += 1; continue; }
    if (query.startsWith("...", index)) { tokens.push({ kind: "punctuation", value: "..." }); index += 3; continue; }
    if (character === '"') {
      const blockString = query.startsWith('"""', index);
      const start = index;
      index += blockString ? 3 : 1;
      let closed = false;
      while (index < query.length) {
        if (query[index] === "\\") { index += 2; continue; }
        if (blockString ? query.startsWith('"""', index) : query[index] === '"') {
          index += blockString ? 3 : 1;
          closed = true;
          break;
        }
        index += 1;
      }
      if (!closed) throw new Error(`${source}: unterminated GraphQL string.`);
      tokens.push({ kind: "string", value: query.slice(start, index) });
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
    if (/-|[0-9]/.test(character)) {
      const match = query.slice(index).match(/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/);
      if (!match) throw new Error(`${source}: invalid GraphQL number at character ${index}.`);
      tokens.push({ kind: "number", value: match[0] });
      index += match[0].length;
      continue;
    }
    if ("!():=@[]{|}&".includes(character)) {
      tokens.push({ kind: "punctuation", value: character });
      index += 1;
      continue;
    }
    throw new Error(`${source}: unexpected character '${character}' at character ${index}.`);
  }
  return tokens;
}

class Parser {
  constructor(tokens, source) { this.tokens = tokens; this.index = 0; this.source = source; }
  peek(value) { return this.tokens[this.index]?.value === value; }
  take() { return this.tokens[this.index++]; }
  expect(value) {
    const token = this.take();
    if (!token || token.value !== value) {
      const unbalanced = [")", "]", "}"].includes(value) ? "unbalanced GraphQL delimiters: " : "";
      throw new Error(`${this.source}: ${unbalanced}expected '${value}'${token ? `, found '${token.value}'` : " at end of operation"}.`);
    }
    return token;
  }
  name() {
    const token = this.take();
    if (token?.kind !== "name") throw new Error(`${this.source}: expected a GraphQL name${token ? `, found '${token.value}'` : " at end of operation"}.`);
    return token.value;
  }
  parseType() {
    let type;
    if (this.peek("[")) { this.take(); type = { kind: "list", ofType: this.parseType() }; this.expect("]"); }
    else type = { kind: "named", name: this.name() };
    if (this.peek("!")) { this.take(); type = { kind: "nonNull", ofType: type }; }
    return type;
  }
  parseValue() {
    const token = this.take();
    if (!token) throw new Error(`${this.source}: expected a value at end of operation.`);
    if (token.kind === "variable") return { kind: "variable", name: token.value };
    if (token.value === "[") {
      const values = [];
      while (!this.peek("]")) values.push(this.parseValue());
      this.expect("]");
      return { kind: "list", values };
    }
    if (token.value === "{") {
      const fields = [];
      while (!this.peek("}")) {
        const name = this.name();
        this.expect(":");
        fields.push({ name, value: this.parseValue() });
      }
      this.expect("}");
      return { kind: "object", fields };
    }
    if (["string", "number"].includes(token.kind)) return { kind: "literal", value: token.value, literalKind: token.kind };
    if (token.kind === "name") return { kind: "literal", value: token.value, literalKind: "enum" };
    throw new Error(`${this.source}: invalid value token '${token.value}'.`);
  }
  parseArguments() {
    if (!this.peek("(")) return [];
    this.take();
    const args = [];
    while (!this.peek(")")) {
      const name = this.name();
      this.expect(":");
      args.push({ name, value: this.parseValue() });
    }
    this.expect(")");
    return args;
  }
  skipDirectives() {
    while (this.peek("@")) { this.take(); this.name(); this.parseArguments(); }
  }
  parseSelectionSet() {
    this.expect("{");
    const selections = [];
    while (!this.peek("}")) {
      if (!this.tokens[this.index]) throw new Error(`${this.source}: unbalanced GraphQL delimiters: unclosed selection set.`);
      if (this.peek("...")) {
        this.take();
        this.expect("on");
        const typeName = this.name();
        this.skipDirectives();
        selections.push({ kind: "fragment", typeName, selections: this.parseSelectionSet() });
        continue;
      }
      const firstName = this.name();
      const fieldName = this.peek(":") ? (this.take(), this.name()) : firstName;
      const args = this.parseArguments();
      this.skipDirectives();
      const selectionsForField = this.peek("{") ? this.parseSelectionSet() : null;
      selections.push({ kind: "field", fieldName, args, selections: selectionsForField });
    }
    this.expect("}");
    return selections;
  }
  parseOperation() {
    const operation = this.name();
    if (operation !== "query" && operation !== "mutation") throw new Error(`${this.source}: expected a named GraphQL query or mutation.`);
    if (this.tokens[this.index]?.kind !== "name" && !this.peek("(")) throw new Error(`${this.source}: operation name is required.`);
    const name = this.tokens[this.index]?.kind === "name" ? this.name() : "unnamed";
    const variables = new Map();
    if (this.peek("(")) {
      this.take();
      while (!this.peek(")")) {
        const token = this.take();
        if (token?.kind !== "variable") throw new Error(`${this.source}: expected a variable declaration.`);
        this.expect(":");
        const type = this.parseType();
        if (this.peek("=")) { this.take(); this.parseValue(); }
        this.skipDirectives();
        if (variables.has(token.value)) throw new Error(`${this.source}: variable $${token.value} is declared more than once.`);
        variables.set(token.value, type);
      }
      this.expect(")");
    }
    this.skipDirectives();
    const selections = this.parseSelectionSet();
    if (this.index !== this.tokens.length) throw new Error(`${this.source}: unexpected token '${this.tokens[this.index].value}' after operation.`);
    return { operation, name, variables, selections };
  }
}

const typeName = (type) => type.kind === "named" ? type.name : typeName(type.ofType);
const typeString = (type) => type.kind === "named" ? type.name : type.kind === "list" ? `[${typeString(type.ofType)}]` : `${typeString(type.ofType)}!`;
const unwrap = (type) => type.replace(/[\[\]!]/g, "");
const isNonNull = (type) => type.endsWith("!");

function validateOperation(ast, source, runtimeVariables) {
  const rootType = ast.operation === "query" ? "Query" : "Mutation";
  const usedVariables = new Set();

  const scanValue = (value) => {
    if (value.kind === "variable") usedVariables.add(value.name);
    if (value.kind === "list") for (const entry of value.values) scanValue(entry);
    if (value.kind === "object") for (const entry of value.fields) scanValue(entry.value);
  };
  const scanSelections = (selections) => {
    for (const selection of selections) {
      if (selection.kind === "fragment") scanSelections(selection.selections);
      else {
        for (const arg of selection.args) scanValue(arg.value);
        if (selection.selections) scanSelections(selection.selections);
      }
    }
  };
  scanSelections(ast.selections);
  for (const name of usedVariables) {
    if (!ast.variables.has(name)) throw new Error(`${source}: variable $${name} is used but not declared.`);
  }
  for (const name of ast.variables.keys()) {
    if (!usedVariables.has(name)) throw new Error(`${source}: variable $${name} is declared but not used.`);
  }

  for (const [name, type] of ast.variables) {
    const definition = githubSchema[typeName(type)];
    if (!definition || !["INPUT_OBJECT", "ENUM", "SCALAR"].includes(definition.kind)) {
      throw new Error(`${source}: variable $${name} uses unknown or non-input type ${typeString(type)}.`);
    }
  }

  const validateInputObject = (value, namedType, location) => {
    const definition = githubSchema[namedType];
    if (definition?.kind !== "INPUT_OBJECT") throw new Error(`${source}: ${location} expects input type ${namedType}.`);
    const entries = value.kind === "object" ? value.fields.map((field) => [field.name, field.value]) : null;
    if (!entries) throw new Error(`${source}: ${location} must be an input object (${namedType}).`);
    const provided = new Set(entries.map(([name]) => name));
    for (const [name] of entries) {
      if (!definition.fields[name]) throw new Error(`${source}: input ${namedType} does not accept field "${name}".`);
    }
    for (const [name, field] of Object.entries(definition.fields)) {
      if (isNonNull(field.type) && !provided.has(name)) throw new Error(`${source}: input ${namedType} is missing required field "${name}".`);
    }
    for (const [name, child] of entries) validateInput(child, definition.fields[name].type, `${namedType}.${name}`);
  };

  const validateRuntimeInput = (value, type, location) => {
    if (value === null || value === undefined) {
      if (isNonNull(type)) throw new Error(`${source}: ${location} is required.`);
      return;
    }
    const bare = type.replace(/!$/, "");
    if (bare.startsWith("[")) {
      if (!Array.isArray(value)) throw new Error(`${source}: ${location} must be a list.`);
      const inner = bare.slice(1, -1);
      value.forEach((entry, index) => validateRuntimeInput(entry, inner, `${location}[${index}]`));
      return;
    }
    const definition = githubSchema[bare];
    if (definition?.kind === "INPUT_OBJECT") {
      const objectValue = { kind: "object", fields: Object.entries(value).map(([name, child]) => ({ name, value: { kind: "runtime", value: child } })) };
      validateRuntimeObject(objectValue, bare, location);
    } else if (definition?.kind === "ENUM" && !definition.values.includes(value)) {
      throw new Error(`${source}: ${location} has invalid ${bare} value "${value}".`);
    }
  };

  const validateRuntimeObject = (objectValue, namedType, location) => {
    const definition = githubSchema[namedType];
    if (definition?.kind !== "INPUT_OBJECT") throw new Error(`${source}: ${location} expects input type ${namedType}.`);
    const provided = new Set(objectValue.fields.map(({ name }) => name));
    for (const { name } of objectValue.fields) {
      if (!definition.fields[name]) throw new Error(`${source}: input ${namedType} does not accept field "${name}".`);
    }
    for (const [name, field] of Object.entries(definition.fields)) {
      if (isNonNull(field.type) && !provided.has(name)) throw new Error(`${source}: input ${namedType} is missing required field "${name}".`);
    }
    for (const { name, value } of objectValue.fields) {
      const fieldType = definition.fields[name].type;
      if (value.kind === "runtime") validateRuntimeInput(value.value, fieldType, `${location}.${name}`);
      else validateInput(value, fieldType, `${namedType}.${name}`);
    }
  };

  const validateInput = (value, expectedType, location) => {
    if (value.kind === "variable") {
      usedVariables.add(value.name);
      const declared = ast.variables.get(value.name);
      if (!declared) throw new Error(`${source}: variable $${value.name} is used but not declared.`);
      const declaredName = typeString(declared);
      if (unwrap(declaredName) !== unwrap(expectedType)) throw new Error(`${source}: variable $${value.name} has type ${declaredName}, but ${location} expects ${expectedType}.`);
      if (Object.hasOwn(runtimeVariables, value.name)) validateRuntimeInput(runtimeVariables[value.name], expectedType, `$${value.name}`);
      return;
    }
    const bare = expectedType.replace(/!$/, "");
    if (bare.startsWith("[")) {
      if (value.kind !== "list") throw new Error(`${source}: ${location} must be a list.`);
      const inner = bare.slice(1, -1);
      value.values.forEach((entry, index) => validateInput(entry, inner, `${location}[${index}]`));
      return;
    }
    const definition = githubSchema[bare];
    if (definition?.kind === "INPUT_OBJECT") { validateInputObject(value, bare, location); return; }
    if (definition?.kind === "ENUM" && value.kind === "literal" && (value.literalKind !== "enum" || !definition.values.includes(value.value))) {
      throw new Error(`${source}: ${location} has invalid ${bare} value "${value.value}".`);
    }
  };

  const validateArguments = (args, expectedArgs, location) => {
    const provided = new Set(args.map(({ name }) => name));
    for (const { name } of args) if (!expectedArgs[name]) throw new Error(`${source}: ${location} does not accept argument "${name}".`);
    for (const [name, type] of Object.entries(expectedArgs)) {
      if (isNonNull(type) && !provided.has(name)) throw new Error(`${source}: ${location} is missing required argument "${name}".`);
    }
    for (const { name, value } of args) validateInput(value, expectedArgs[name], `${location}(${name})`);
  };

  const possibleType = (parentName, fragmentName) => {
    if (parentName === fragmentName) return true;
    const parent = githubSchema[parentName];
    const fragment = githubSchema[fragmentName];
    if (!parent || !fragment) return false;
    if (parent.kind === "UNION") return parent.members.includes(fragmentName);
    if (parent.kind === "INTERFACE") return fragment.kind === "OBJECT" && fragment.interfaces?.includes(parentName);
    if (parent.kind === "OBJECT" && fragment.kind === "INTERFACE") return parent.interfaces?.includes(fragmentName);
    return false;
  };

  const validateSelectionSet = (selections, parentName) => {
    const parent = githubSchema[parentName];
    if (!parent || !["OBJECT", "INTERFACE", "UNION"].includes(parent.kind)) throw new Error(`${source}: type ${parentName} cannot have a selection set.`);
    for (const selection of selections) {
      if (selection.kind === "fragment") {
        if (!possibleType(parentName, selection.typeName)) throw new Error(`${source}: inline fragment on ${selection.typeName} cannot apply to ${parentName}.`);
        validateSelectionSet(selection.selections, selection.typeName);
        continue;
      }
      const name = selection.fieldName;
      if (name === "__typename") {
        if (selection.args.length) throw new Error(`${source}: __typename does not accept arguments.`);
        if (selection.selections) throw new Error(`${source}: __typename cannot have a selection set.`);
        continue;
      }
      if (parent.kind === "UNION") throw new Error(`${source}: cannot select field "${name}" directly on union ${parentName}; use an inline fragment.`);
      const field = parent.fields?.[name];
      if (!field) throw new Error(`${source}: field "${name}" does not exist on ${parentName}.`);
      validateArguments(selection.args, field.args || {}, `${parentName}.${name}`);
      const named = unwrap(field.type);
      const resultType = githubSchema[named];
      if (selection.selections) {
        if (!resultType || !["OBJECT", "INTERFACE", "UNION"].includes(resultType.kind)) throw new Error(`${source}: field ${parentName}.${name} of type ${field.type} cannot have a selection set.`);
        validateSelectionSet(selection.selections, named);
      } else if (resultType && ["OBJECT", "INTERFACE", "UNION"].includes(resultType.kind)) {
        throw new Error(`${source}: field ${parentName}.${name} of type ${field.type} requires a selection set.`);
      }
    }
  };

  validateSelectionSet(ast.selections, rootType);
  for (const name of ast.variables.keys()) {
    if (!usedVariables.has(name)) throw new Error(`${source}: variable $${name} is declared but not used.`);
  }
}

export function assertValidGraphQL(query, source = "GraphQL operation", runtimeVariables = {}) {
  const parser = new Parser(tokenize(query, source), source);
  const ast = parser.parseOperation();
  validateOperation(ast, source, runtimeVariables);
}
