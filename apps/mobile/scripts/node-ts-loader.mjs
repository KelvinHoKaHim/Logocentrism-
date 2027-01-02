import { pathToFileURL } from 'node:url';
import { dirname, resolve as resolvePath } from 'node:path';
import { fileURLToPath } from 'node:url';

const srcRoot = resolvePath(dirname(fileURLToPath(import.meta.url)), '../src');

function withTsExtension(specifier) {
  if (specifier.endsWith('.ts') || specifier.endsWith('.js') || specifier.endsWith('.mjs')) {
    return specifier;
  }
  return `${specifier}.ts`;
}

export async function resolve(specifier, context, nextResolve) {
  let nextSpecifier = specifier;
  if (specifier.startsWith('@/')) {
    nextSpecifier = pathToFileURL(resolvePath(srcRoot, specifier.slice(2))).href;
  }
  try {
    return await nextResolve(nextSpecifier, context);
  } catch (error) {
    if (error?.code !== 'ERR_MODULE_NOT_FOUND' && error?.code !== 'ERR_UNSUPPORTED_DIR_IMPORT') {
      throw error;
    }
    return nextResolve(withTsExtension(nextSpecifier), context);
  }
}
