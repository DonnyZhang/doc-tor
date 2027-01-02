import { createHash } from "node:crypto";
import { existsSync, readFileSync, statSync } from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";
import { compileScript, compileTemplate, parse } from "vue/compiler-sfc";

const TESTS_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(TESTS_DIR, "..");
const SRC_DIR = path.join(FRONTEND_ROOT, "src");

let installed = false;

function isExistingFile(filePath: string): boolean {
  try {
    return existsSync(filePath) && statSync(filePath).isFile();
  } catch {
    return false;
  }
}

function resolveWithExtensions(basePath: string): string | null {
  const candidates = [
    basePath,
    `${basePath}.ts`,
    `${basePath}.vue`,
    path.join(basePath, "index.ts"),
  ];
  for (const candidate of candidates) {
    if (isExistingFile(candidate)) {
      return candidate;
    }
  }
  return null;
}

function isInsideFrontend(filePath: string): boolean {
  const rel = path.relative(FRONTEND_ROOT, filePath);
  return !rel.startsWith("..") && !path.isAbsolute(rel);
}

function transpileTypeScript(code: string, filePath: string): string {
  const result = ts.transpileModule(code, {
    fileName: filePath,
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
      verbatimModuleSyntax: false,
      isolatedModules: true,
    },
  });
  return result.outputText;
}

function compileVueSfc(source: string, filePath: string): string {
  const { descriptor, errors } = parse(source, { filename: filePath });
  if (errors.length > 0) {
    const messages = errors.map((err) => err.message).join("; ");
    throw new Error(`Failed to parse Vue SFC ${path.basename(filePath)}: ${messages}`);
  }
  const id = createHash("sha256").update(filePath).digest("hex").slice(0, 8);

  if (descriptor.script || descriptor.scriptSetup) {
    const compiled = compileScript(descriptor, {
      id,
      inlineTemplate: true,
      templateOptions: {
        compilerOptions: {
          mode: "module",
        },
      },
    });
    return transpileTypeScript(compiled.content, `${filePath}.ts`);
  }

  const templateContent = descriptor.template?.content ?? "";
  const compiledTpl = compileTemplate({
    source: templateContent,
    filename: filePath,
    id,
  });
  return transpileTypeScript(
    `${compiledTpl.code}\nexport default { render };\n`,
    `${filePath}.ts`,
  );
}

export function installVueTestLoader(): void {
  if (installed) return;
  installed = true;

  registerHooks({
    resolve(specifier, context, nextResolve) {
      if (specifier.endsWith(".css")) {
        return {
          url: "data:text/javascript,export default {}",
          shortCircuit: true,
        };
      }

      if (specifier.startsWith("@/")) {
        const mapped = path.join(SRC_DIR, specifier.slice(2));
        const resolved = resolveWithExtensions(mapped);
        if (resolved) {
          return {
            url: pathToFileURL(resolved).href,
            shortCircuit: true,
          };
        }
      }

      if (
        (specifier.startsWith("./") || specifier.startsWith("../")) &&
        context.parentURL?.startsWith("file:")
      ) {
        const parentPath = fileURLToPath(context.parentURL);
        if (isInsideFrontend(parentPath) && !parentPath.includes("node_modules")) {
          const targetBase = path.resolve(path.dirname(parentPath), specifier);
          const resolved = resolveWithExtensions(targetBase);
          if (resolved) {
            return {
              url: pathToFileURL(resolved).href,
              shortCircuit: true,
            };
          }
        }
      }

      return nextResolve(specifier, context);
    },

    load(url, context, nextLoad) {
      if (!url.startsWith("file:")) {
        return nextLoad(url, context);
      }

      const filePath = fileURLToPath(new URL(url));
      if (filePath.includes("node_modules") || !isInsideFrontend(filePath)) {
        return nextLoad(url, context);
      }

      if (filePath.endsWith(".vue")) {
        const source = readFileSync(filePath, "utf8");
        return {
          format: "module",
          source: compileVueSfc(source, filePath),
          shortCircuit: true,
        };
      }

      if (filePath.endsWith(".ts")) {
        const source = readFileSync(filePath, "utf8");
        return {
          format: "module",
          source: transpileTypeScript(source, filePath),
          shortCircuit: true,
        };
      }

      return nextLoad(url, context);
    },
  });
}
