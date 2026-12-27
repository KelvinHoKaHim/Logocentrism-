import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const openApiPath = path.resolve(__dirname, '../../../shared/schemas/openapi.json');
const outPath = path.resolve(__dirname, '../src/api/generated.ts');

const spec = JSON.parse(fs.readFileSync(openApiPath, 'utf-8'));
const schemas = spec?.components?.schemas ?? {};

function safeName(name) {
  return name.replace(/[^A-Za-z0-9_]/g, '_');
}

function schemaToTs(schema, indent = 0) {
  if (!schema || typeof schema !== 'object') {
    return 'unknown';
  }
  if (schema.$ref) {
    const refName = schema.$ref.split('/').pop();
    return safeName(refName || 'unknown');
  }
  if (Array.isArray(schema.anyOf)) {
    return schema.anyOf.map((s) => schemaToTs(s, indent)).join(' | ');
  }
  if (Array.isArray(schema.oneOf)) {
    return schema.oneOf.map((s) => schemaToTs(s, indent)).join(' | ');
  }
  if (Array.isArray(schema.enum)) {
    return schema.enum.map((v) => JSON.stringify(v)).join(' | ');
  }
  if (Object.prototype.hasOwnProperty.call(schema, 'const')) {
    return JSON.stringify(schema.const);
  }
  switch (schema.type) {
    case 'string':
      return 'string';
    case 'integer':
    case 'number':
      return 'number';
    case 'boolean':
      return 'boolean';
    case 'null':
      return 'null';
    case 'array':
      return `Array<${schemaToTs(schema.items, indent)}>`;
    case 'object': {
      const props = schema.properties ?? {};
      const required = new Set(schema.required ?? []);
      const keys = Object.keys(props);
      if (keys.length === 0) {
        if (schema.additionalProperties && typeof schema.additionalProperties === 'object') {
          return `Record<string, ${schemaToTs(schema.additionalProperties, indent)}>`;
        }
        return 'Record<string, unknown>';
      }
      const pad = ' '.repeat(indent + 2);
      const closePad = ' '.repeat(indent);
      const lines = keys.map((key) => {
        const opt = required.has(key) ? '' : '?';
        const propKey = /^[A-Za-z_][A-Za-z0-9_]*$/.test(key) ? key : JSON.stringify(key);
        return `${pad}${propKey}${opt}: ${schemaToTs(props[key], indent + 2)};`;
      });
      return `{\n${lines.join('\n')}\n${closePad}}`;
    }
    default:
      return 'unknown';
  }
}

const header = `/**
 * AUTO-GENERATED from shared/schemas/openapi.json by scripts/generate-api-types.mjs.
 * Do not edit manually; run \`npm run generate:api\` after backend schema changes.
 */

`;

const blocks = [];
for (const name of Object.keys(schemas).sort()) {
  const schema = schemas[name];
  const tsName = safeName(name);
  if (schema.type === 'object' && schema.properties && Object.keys(schema.properties).length > 0) {
    const tsBody = schemaToTs(schema, 0);
    blocks.push(`export interface ${tsName} ${tsBody}`);
  } else {
    blocks.push(`export type ${tsName} = ${schemaToTs(schema, 0)};`);
  }
}

fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(outPath, header + blocks.join('\n\n') + '\n', 'utf-8');
console.log(`Generated ${blocks.length} TypeScript types -> ${outPath}`);
