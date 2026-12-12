import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const [frontendRoot, optionsJson, ...files] = process.argv.slice(2);
const { prefixes, ignored } = JSON.parse(optionsJson);
const ignoredExports = new Set(ignored);
const transportNames = new Set([
  "fetch",
  "apiGet",
  "apiPost",
  "apiPut",
  "apiPatch",
  "apiDelete",
]);
const loopTypes = new Set([
  "ForStatement",
  "ForOfStatement",
  "ForInStatement",
  "WhileStatement",
  "DoWhileStatement",
]);
const functionTypes = new Set([
  "ArrowFunctionExpression",
  "FunctionExpression",
  "FunctionDeclaration",
]);

function memberName(node) {
  if (node?.type !== "MemberExpression") return undefined;
  return node.computed ? node.property.value : node.property.name;
}

function finiteLiteral(node) {
  return (
    node?.type === "ArrayExpression" &&
    node.elements.every((element) => element?.type !== "SpreadElement")
  );
}

function mapCall(node) {
  return (
    node?.type === "CallExpression" &&
    ["map", "forEach"].includes(memberName(node.callee))
  );
}

const rule = {
  meta: {
    messages: {
      CGF001:
        "Возможен HTTP-запрос на каждой итерации. Проверьте пакетный запрос или пагинацию.",
      CGF002:
        "Возможен параллельный HTTP-запрос на каждый элемент списка. Проверьте ограничение параллелизма или используйте пакетный запрос.",
      CGF003:
        "$effect меняет счётчик, который сам читает, и снова отправляет HTTP-запрос.",
    },
  },
  create(context) {
    const source = context.sourceCode;
    const groups = new Set();

    function variableOf(node) {
      if (node?.type !== "Identifier") return undefined;
      for (let scope = source.getScope(node); scope; scope = scope.upper) {
        const variable = scope.set.get(node.name);
        if (variable) return variable;
      }
      return undefined;
    }

    function binding(node) {
      return variableOf(node)?.defs[0];
    }

    function apiImport(node, importType) {
      const def = binding(node);
      if (
        def?.type === "ImportBinding" &&
        def.node.type === importType &&
        def.node.importKind !== "type" &&
        def.parent.importKind !== "type" &&
        prefixes.some((prefix) => def.parent.source.value.startsWith(prefix))
      ) {
        return def.node;
      }
      return undefined;
    }

    function isGlobal(node, name) {
      return (
        node?.type === "Identifier" && node.name === name && !binding(node)
      );
    }

    function isApiTransport(name, knownOnly) {
      return (
        transportNames.has(name) || (!knownOnly && !ignoredExports.has(name))
      );
    }

    function isTransport(node, knownOnly = false) {
      if (node?.type === "Identifier") {
        const imported = apiImport(node, "ImportSpecifier");
        if (imported) {
          return isApiTransport(
            imported.imported.name ?? imported.imported.value,
            knownOnly,
          );
        }
        return (
          transportNames.has(node.name) &&
          !binding(node) &&
          (!knownOnly || node.name === "fetch")
        );
      }
      return (
        node?.type === "MemberExpression" &&
        ((memberName(node) === "fetch" &&
          ["window", "globalThis"].some((name) =>
            isGlobal(node.object, name),
          )) ||
          (apiImport(node.object, "ImportNamespaceSpecifier") &&
            isApiTransport(memberName(node), knownOnly)))
      );
    }

    function accumulation(map) {
      const outer = map.parent;
      if (
        memberName(map.callee) === "map" &&
        outer?.type === "CallExpression" &&
        outer.arguments[0] === map &&
        ["all", "allSettled"].includes(memberName(outer.callee)) &&
        isGlobal(outer.callee.object, "Promise")
      ) {
        return { node: outer, messageId: "CGF002" };
      }
      return { node: map, messageId: "CGF001" };
    }

    function reportMap(map) {
      const receiver = map.callee.object;
      if (finiteLiteral(receiver)) return;
      const group = accumulation(map);
      if (group.messageId === "CGF002" && boundedSlice(receiver)) return;
      report(group.node, group.messageId);
    }

    function positiveConstant(node) {
      const def = binding(node);
      const value = def?.parent?.kind === "const" ? def.node.init : node;
      return value?.type === "Literal" &&
        Number.isSafeInteger(value.value) &&
        value.value > 0
        ? value.value
        : undefined;
    }

    function boundedSlice(receiver) {
      const batchVariable = variableOf(receiver);
      const batch = batchVariable?.defs[0];
      const slice = batch?.node.init;
      if (
        batch?.parent?.kind !== "const" ||
        slice?.type !== "CallExpression" ||
        memberName(slice.callee) !== "slice" ||
        slice.arguments.length !== 2
      )
        return false;
      if (
        batchVariable.references.some(
          (ref) => ref.isRead() && ref.identifier !== receiver,
        )
      )
        return false;
      const [start, end] = slice.arguments;
      if (
        start.type !== "Identifier" ||
        end.type !== "BinaryExpression" ||
        end.operator !== "+" ||
        end.left.type !== "Identifier"
      )
        return false;
      const width = positiveConstant(end.right);
      const offset = variableOf(start);
      if (!width || width > 8 || !offset || variableOf(end.left) !== offset)
        return false;
      return increasingLoopCounter(offset, batch.node);
    }

    function increasingLoopCounter(offset, batch) {
      const def = offset.defs[0];
      const loop = def?.parent?.parent;
      if (
        def?.parent?.kind !== "let" ||
        def.node.init?.type !== "Literal" ||
        def.node.init.value !== 0 ||
        loop?.type !== "ForStatement" ||
        batch.range[0] < loop.body.range[0] ||
        batch.range[1] > loop.body.range[1]
      )
        return false;
      const update = loop.update;
      const target =
        update?.type === "UpdateExpression" && update.operator === "++"
          ? update.argument
          : update?.type === "AssignmentExpression" &&
              update.operator === "+=" &&
              positiveConstant(update.right)
            ? update.left
            : undefined;
      return (
        variableOf(target) === offset &&
        offset.references.every(
          (ref) =>
            !ref.isWrite() ||
            ref.identifier === def.node.id ||
            ref.identifier === target,
        )
      );
    }

    function report(node, messageId) {
      if (groups.has(node)) return;
      groups.add(node);
      context.report({ node, messageId });
    }

    function inspectRepeatedRequest(node) {
      for (
        let child = node, parent = node.parent;
        parent;
        child = parent, parent = parent.parent
      ) {
        if (
          loopTypes.has(parent.type) &&
          child !== parent.init &&
          child !== parent.right &&
          child !== parent.left
        ) {
          report(parent, "CGF001");
          return;
        }
        if (functionTypes.has(parent.type)) {
          const call = parent.parent;
          if (mapCall(call) && call.arguments[0] === parent) reportMap(call);
          return;
        }
      }
    }

    function incrementedCounter(expr) {
      if (expr.type === "UpdateExpression" && expr.operator === "++")
        return expr.argument;
      if (
        expr.type === "AssignmentExpression" &&
        expr.operator === "=" &&
        expr.right.type === "BinaryExpression" &&
        expr.right.operator === "+" &&
        expr.right.right.type === "Literal" &&
        expr.right.right.value === 1 &&
        expr.left.type === "Identifier" &&
        expr.right.left.type === "Identifier" &&
        expr.left.name === expr.right.left.name
      )
        return expr.left;
      return undefined;
    }

    function isStateCounter(node, callback) {
      const def = binding(node);
      const init = def?.node.init;
      return (
        def?.type === "Variable" &&
        def.parent.kind === "let" &&
        def.node.id.type === "Identifier" &&
        init?.type === "CallExpression" &&
        isGlobal(init.callee, "$state") &&
        init.arguments.length === 1 &&
        init.arguments[0].type === "Literal" &&
        init.arguments[0].value === 0 &&
        def.node.range[0] < callback.range[0]
      );
    }

    function inspectEffect(node) {
      if (
        !/\.svelte(?:\.[jt]s)?$/.test(context.filename) ||
        node.parent?.type !== "ExpressionStatement" ||
        !isGlobal(node.callee, "$effect")
      )
        return;
      const callback = node.arguments[0];
      if (
        !functionTypes.has(callback?.type) ||
        callback.async ||
        callback.body.type !== "BlockStatement"
      )
        return;

      let counter;
      let request;
      // Only straight-line effects containing standalone requests and one counter increment.
      for (const statement of callback.body.body) {
        if (statement.type !== "ExpressionStatement") return;
        const expr = statement.expression;
        const candidate =
          expr.type === "UnaryExpression" && expr.operator === "void"
            ? expr.argument
            : expr;
        if (
          candidate.type === "CallExpression" &&
          !candidate.optional &&
          !candidate.callee.optional &&
          isTransport(candidate.callee, true)
        ) {
          request = candidate;
        } else if (
          !counter &&
          isStateCounter(incrementedCounter(expr), callback)
        ) {
          counter = expr;
        } else {
          return;
        }
      }
      if (counter && request) report(counter, "CGF003");
    }

    return {
      CallExpression(node) {
        if (isTransport(node.callee)) inspectRepeatedRequest(node);
        if (mapCall(node) && isTransport(node.arguments[0])) reportMap(node);
        inspectEffect(node);
      },
    };
  },
};

function check() {
  const projectRequire = createRequire(resolve(frontendRoot, "package.json"));
  const { Linter } = projectRequire("eslint");
  const { parser: tsParser } = projectRequire("typescript-eslint");
  const linter = new Linter();
  const config = [
    {
      files: ["**/*.{js,ts,svelte}"],
      plugins: { cg: { rules: { frontend: rule } } },
      rules: { "cg/frontend": "error" },
    },
    { files: ["**/*.{js,ts}"], languageOptions: { parser: tsParser } },
  ];
  if (files.some((file) => file.endsWith(".svelte"))) {
    const requireFromSveltePlugin = createRequire(
      projectRequire.resolve("eslint-plugin-svelte"),
    );
    config.push({
      files: ["**/*.svelte"],
      languageOptions: {
        parser: requireFromSveltePlugin("svelte-eslint-parser"),
        parserOptions: { parser: tsParser },
      },
    });
  }

  for (const file of files) {
    try {
      // The basename selects the parser and works for filenames outside the current directory.
      const filename = file.split(/[\\/]/).at(-1);
      const messages = linter.verify(readFileSync(file, "utf8"), config, {
        filename,
        allowInlineConfig: false,
      });
      for (const { line, column, messageId, message } of messages) {
        const id = messageId ?? "CGF000";
        const warning = id === "CGF001" || id === "CGF002";
        if (!warning) process.exitCode = 1;
        console.log(
          `${file}:${line ?? 1}:${column ?? 1}: ${id} ${warning ? "предупреждение" : "ошибка"}: ${message}`,
        );
      }
    } catch (error) {
      process.exitCode = 1;
      console.error(`${file}: CGF000: ${error.message}`);
    }
  }
}

try {
  check();
} catch (error) {
  process.exitCode = 1;
  console.error(
    `CGF000: Не удалось загрузить зависимости фронтенда из ${frontendRoot}. Установите их и проверьте версию Node.js. ${error.message}`,
  );
}
