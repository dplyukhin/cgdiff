/**
 * @name Normalized call graph (TypeScript)
 * @description Source functions and resolved call edges in the cgdiff schema.
 * @kind table
 * @id cgdiff/typescript/callgraph
 */

import javascript
private import semmle.javascript.internal.NameResolution
private import semmle.javascript.internal.TypeResolution

/** A module, or a namespace in one: declarations there have stable names. */
predicate topLevel(StmtContainer c) {
  c instanceof TopLevel
  or
  topLevel(c.(NamespaceDeclaration).getEnclosingContainer())
}

/** The names of the namespaces around `c`, each followed by a dot. */
string nsPrefix(StmtContainer c) {
  c instanceof TopLevel and result = ""
  or
  exists(NamespaceDeclaration ns | ns = c |
    result = nsPrefix(ns.getEnclosingContainer()) + ns.getName() + "."
  )
}

/** `a.b.c` for an access path, as in a callee or a computed member name. */
string pathText(Expr e) {
  result = e.(VarAccess).getName()
  or
  result = pathText(e.(DotExpr).getBase()) + "." + e.(DotExpr).getPropertyName()
}

/** Classes and interfaces declared in a module or namespace, or held by a constant there. */
string typeName(ClassOrInterface t) {
  topLevel(t.(Stmt).getContainer()) and
  result = nsPrefix(t.(Stmt).getContainer()) + t.getName()
  or
  exists(VariableDeclarator d |
    d.getInit().getUnderlyingValue() = t and
    topLevel(d.getContainer()) and
    result = nsPrefix(d.getContainer()) + d.getBindingPattern().(VarDecl).getName()
  )
}

/** The constant in a module or namespace that holds `o`, possibly nested in other object literals. */
VariableDeclarator objectRoot(ObjectExpr o, string path) {
  result.getInit().getUnderlyingValue() = o and
  topLevel(result.getContainer()) and
  path = nsPrefix(result.getContainer()) + result.getBindingPattern().(VarDecl).getName()
  or
  exists(ValueProperty p, string outer |
    p.getInit().getUnderlyingValue() = o and
    result = objectRoot(p.getObjectExpr(), outer) and
    path = outer + "." + p.getName()
  )
}

/** Getters and setters share their property's name, so they are prefixed as in the source. */
string memberName(MemberDeclaration m) {
  exists(string name |
    name = m.getName()
    or
    not exists(m.getName()) and name = "[" + pathText(m.getNameExpr()) + "]"
  |
    if m instanceof GetterMethodDeclaration
    then result = "get " + name
    else
      if m instanceof SetterMethodDeclaration
      then result = "set " + name
      else result = name
  )
}

/** A template literal's text as written, with `${name}` for its substitutions. */
string templatePart(Expr part) {
  result = part.(TemplateElement).getRawValue()
  or
  not part instanceof TemplateElement and
  if exists(pathText(part)) then result = "${" + pathText(part) + "}" else result = "${…}"
}

/** A test title: a string, or a template as written (`\`retries ${n} times\``). */
string title(Expr e) {
  result = "\"" + e.getStringValue() + "\""
  or
  e instanceof TemplateLiteral and
  not exists(e.getStringValue()) and
  result = "`" + concat(int i | | templatePart(e.(TemplateLiteral).getElement(i)) order by i) + "`"
}

/**
 * A call statement that passes a function, directly in a module or, with a
 * title, directly in a `describe` callback: how test frameworks declare tests
 * (`test('connects', async (t) => ...)`, `test.before(...)`, `describe('x', () =>
 * { it('y', ...) })`). Its callbacks are named after the callee and the title.
 */
string callbackLabel(CallExpr c) {
  exists(ExprStmt s, string args, string prefix |
    s.getExpr() = c and
    c.getAnArgument().getUnderlyingValue() instanceof Function and
    (
      args = title(c.getArgument(0)).regexpReplaceAll("\\s+", " ")
      or
      not exists(title(c.getArgument(0))) and args = ""
    ) and
    (
      topLevel(s.getContainer()) and prefix = nsPrefix(s.getContainer())
      or
      args != "" and
      exists(CallExpr outer |
        s.getContainer() = outer.getAnArgument().getUnderlyingValue() and
        pathText(outer.getCallee()).regexpMatch("(describe|context|suite)(\\..*)?") and
        prefix = callbackLabel(outer) + " > "
      )
    ) and
    result = prefix + pathText(c.getCallee()) + "(" + args + ")"
  )
}

/**
 * `f` has a name that does not depend on its position: it is declared by
 * `decl` and named `label` within its module. Overload signatures share their
 * implementation's name, and interface properties with function types count
 * as methods.
 */
predicate declares(Function f, AstNode decl, string label) {
  decl = f.(FunctionDeclStmt) and
  topLevel(decl.(Stmt).getContainer()) and
  label = nsPrefix(decl.(Stmt).getContainer()) + f.getName()
  or
  exists(ExportDefaultDeclaration e |
    decl = e and
    [e.getOperand(), e.getOperand().(Expr).getUnderlyingValue()] = f and
    not exists(f.getIdentifier()) and
    label = "default"
  )
  or
  exists(VariableDeclarator d |
    decl = d and
    d.getInit().getUnderlyingValue() = f and
    topLevel(d.getContainer()) and
    label = nsPrefix(d.getContainer()) + d.getBindingPattern().(VarDecl).getName()
  )
  or
  exists(MemberDeclaration m |
    decl = m and
    label = typeName(m.getDeclaringType()) + "." + memberName(m)
  |
    f = m.(MethodDeclaration).getBody() and not m.(ConstructorDeclaration).isSynthetic()
    or
    f = m.(FieldDeclaration).getInit().getUnderlyingValue()
    or
    m.getDeclaringType() instanceof InterfaceDefinition and
    f =
      m.(FieldDeclaration)
          .getTypeAnnotation()
          .(TypeExpr)
          .stripParens()
          .(FunctionTypeExpr)
          .getFunction()
  )
  or
  exists(ValueProperty p, string path |
    decl = p and
    f = p.getInit().getUnderlyingValue() and
    exists(objectRoot(p.getObjectExpr(), path)) and
    label = path + "." + p.getName()
  )
  or
  exists(CallExpr c |
    decl = c and
    f = c.getAnArgument().getUnderlyingValue() and
    label = callbackLabel(c)
  )
}

/** The named function that owns code in `c`; anonymous functions belong to their enclosing one. */
Function owner(StmtContainer c) {
  declares(c, _, _) and result = c
  or
  not declares(c, _, _) and result = owner(c.getEnclosingContainer())
}

bindingset[path]
string stripExtension(string path) { result = path.regexpReplaceAll("(\\.d)?\\.[cm]?[jt]sx?$", "") }

/**
 * The module's path in its npm package, such as `@temporalio/client/connection`
 * for `packages/client/src/connection.ts`: `src/` and a final `index` are dropped.
 */
string grp(File f) {
  exists(NpmPackage p, string dir, string path, string name, string mod |
    f = p.getAFile() and
    dir = p.(Folder).getRelativePath() and
    (
      if dir = ""
      then path = f.getRelativePath()
      else path = f.getRelativePath().suffix(dir.length() + 1)
    ) and
    mod = stripExtension(path).regexpReplaceAll("^src/", "").regexpReplaceAll("(^|/)index$", "") and
    (
      name = p.getPackageJson().getDeclaredPackageName()
      or
      not exists(p.getPackageJson().getDeclaredPackageName()) and name = dir
    ) and
    if mod = "" then result = name else result = name + "/" + mod
  )
  or
  not f = any(NpmPackage p).getAFile() and
  result = stripExtension(f.getRelativePath())
}

string label(Function f) { declares(f, _, result) }

string fid(Function f) { result = grp(f.getFile()) + "." + label(f) }

/** Overload signatures and their implementation are one function, spanning all of them. */
query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(File f |
    exists(Function fn | declares(fn, _, l) and fn.getFile() = f and id = fid(fn) and g = grp(f)) and
    file = f.getRelativePath() and
    startLine =
      min(Function fn, AstNode d |
        declares(fn, d, l) and fn.getFile() = f
      |
        d.getLocation().getStartLine()
      ) and
    endLine =
      max(Function fn, AstNode d |
        declares(fn, d, l) and fn.getFile() = f
      |
        d.getLocation().getEndLine()
      )
  )
}

/** The class or interface that type `t` names, looking through unions such as `T | undefined`. */
ClassOrInterface typeDecl(NameResolution::Node t) {
  t = TypeResolution::trackType(result)
  or
  result = typeDecl(t.(GenericTypeExpr).getTypeAccess())
  or
  result = typeDecl(t.(UnionTypeExpr).getAnElementType())
}

/** The element type of an array type `T[]`, `readonly T[]` or `Array<T>`. */
NameResolution::Node elementType(NameResolution::Node t) {
  result = t.(ArrayTypeExpr).getElementType()
  or
  result = elementType(t.(ReadonlyTypeExpr).getElementType())
  or
  result = elementType(t.(UnionTypeExpr).getAnElementType())
  or
  t.(GenericTypeExpr).getTypeAccess().(LocalTypeAccess).getName() =
    ["Array", "ReadonlyArray", "Iterable", "Set", "ReadonlySet"] and
  result = t.(GenericTypeExpr).getTypeArgument(0)
}

/**
 * The declared type of `e`, also through `a ?? b`, `a || b`, `c ? a : b`,
 * array elements and `for (const x of xs)`, which the library's type
 * resolution does not follow; for example `for (const p of options.plugins ?? [])`.
 */
NameResolution::Node declaredType(Expr e) {
  TypeResolution::valueHasType(e, result)
  or
  result =
    declaredType([e.(NullishCoalescingExpr).getLeftOperand(), e.(LogOrExpr).getLeftOperand()])
  or
  result = declaredType(e.(ConditionalExpr).getABranch())
  or
  result = declaredType([e.(ParExpr).getExpression(), e.(NonNullAssertion).getExpression()])
  or
  result = elementType(declaredType(e.(IndexExpr).getBase()))
  or
  exists(VariableDeclarator d |
    not exists(d.getTypeAnnotation()) and
    result = declaredType(d.getInit()) and
    e = d.getBindingPattern().(VarDecl).getVariable().getAnAccess()
  )
  or
  exists(ForOfStmt loop |
    result = elementType(declaredType(loop.getIterationDomain())) and
    e =
      loop.getIterator()
          .(DeclStmt)
          .getADecl()
          .getBindingPattern()
          .(VarDecl)
          .getVariable()
          .getAnAccess()
  )
}

/** Direct supertypes, from `extends` and `implements`. */
ClassOrInterface superType(ClassOrInterface c) {
  c.(ClassDefinition).getSuperClass() = NameResolution::trackClassValue(result)
  or
  result = typeDecl(c.getASuperInterface())
}

/** The function named `name` that `c` declares or inherits. */
Function memberFunction(ClassOrInterface c, string name) {
  exists(MemberDeclaration m | m = c.getMember(name) and not m.isStatic() | declares(result, m, _))
  or
  not exists(c.getMember(name)) and result = memberFunction(superType(c), name)
}

/** Method calls whose receiver has a declared class or interface type that `declaredType` adds. */
Function typedCallee(InvokeExpr call) {
  exists(PropAccess callee |
    callee =
      [call.getCallee(), call.getCallee().(NonNullAssertion).getExpression()]
          .getUnderlyingReference() and
    result = memberFunction(typeDecl(declaredType(callee.getBase())), callee.getPropertyName())
  )
}

/**
 * Calls resolved by CodeQL's call graph, which combines type tracking with the
 * declared types of receivers, so a call through an interface points at the
 * interface member. Named functions used as values (`this.handle.bind(this)`,
 * `setHandler(signal, onSignal)`) are included as references, and so are getters
 * and setters run by a property access. Calls to anonymous functions are left out.
 */
predicate edge(Function caller, Function callee, DataFlow::Node site) {
  caller = owner(site.getContainer()) and
  exists(label(callee)) and
  (
    callee = site.(DataFlow::InvokeNode).getACallee()
    or
    callee = typedCallee(site.asExpr())
    or
    exists(string name |
      name = site.(DataFlow::PropRead).getPropertyName()
      or
      name = site.asExpr().(VarAccess).getName()
    |
      not site = any(DataFlow::InvokeNode i).getCalleeNode() and
      callee = site.getAFunctionValue().getFunction() and
      label(callee).regexpMatch("(.*\\.)?\\Q" + name + "\\E") and
      not callee = any(ConstructorDeclaration c).getBody()
    )
    or
    callee = site.(DataFlow::PropRef).getAnAccessorCallee().getFunction()
  )
}

/**
 * Packages and Node.js modules imported by name and not found in the source.
 * Node.js modules resolve to CodeQL's externs, which are outside the source.
 */
predicate externalModule(string path) {
  exists(Import i |
    path = i.getImportedPathString() and
    not path.charAt(0) = "." and
    not exists(i.getImportedModule().getFile().getRelativePath())
  )
}

/**
 * Calls into external modules, by access path: `credentials.createSsl` for
 * `grpc.credentials.createSsl()`, and `Client.close` for `close` on an instance
 * of the module's `Client`, including values declared with that type.
 */
predicate libraryCall(DataFlow::InvokeNode call, string mod, string label) {
  exists(API::Node m, string path, string a |
    externalModule(path) and
    m = API::moduleImport(path) and
    mod = path.regexpReplaceAll("^node:", "")
  |
    call = m.getMember(a).getACall() and label = a
    or
    call = m.getMember(a).getAnInstantiation() and label = a + ".constructor"
    or
    exists(string b |
      call = m.getMember(a).getMember(b).getACall()
      or
      call = m.getMember(a).getInstance().getMember(b).getACall()
    |
      // `path.resolve` whether `path` is a default or a namespace import
      if a = "default" then label = b else label = a + "." + b
    )
  )
}

query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Function caller, DataFlow::Node site |
    file = site.getFile().getRelativePath() and
    line = site.getStartLine() and
    callerId = fid(caller)
  |
    exists(Function callee |
      edge(caller, callee, site) and
      calleeId = fid(callee) and
      calleeGrp = grp(callee.getFile()) and
      calleeLabel = label(callee)
    )
    or
    caller = owner(site.getContainer()) and
    libraryCall(site, calleeGrp, calleeLabel) and
    calleeId = calleeGrp + "." + calleeLabel
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(TopLevel t).getFile().getRelativePath() }

/**
 * Names a package exports from its entry points: `main` and the exact paths
 * of `exports`, except `internal` ones. Wildcard paths (`./lib/*`) expose every
 * module for compatibility, so they are left out.
 */
predicate apiName(LexicalName v) {
  exists(PackageJson pkg, string path |
    not pkg.isPrivate() and
    not path.regexpMatch("(.*/)?internal(/.*)?") and
    pkg.getExportedModule(path).(ES2015Module).exportsAs(v, _)
  )
  or
  // `import { X } from './x'; export { X };`
  exists(ImportSpecifier spec |
    apiName(spec.getLocal().(LexicalDecl).getALexicalName()) and
    spec.getImportDeclaration()
        .getImportedModule()
        .(ES2015Module)
        .exportsAs(v, spec.getImportedName())
  )
}

/** Declarations marked as not API by TSDoc's `@internal` or TypeDoc's `@hidden`. */
predicate hidden(AstNode decl) {
  exists(JSDoc doc, AstNode n |
    n = [decl, decl.getParent(), decl.getParent().getParent()] and
    doc.getComment().getNextToken() = n.getFirstToken() and
    doc.getATag().getTitle() = ["internal", "hidden"]
  )
}

/** A declaration that an exported name refers to. */
predicate apiDecl(AstNode decl) {
  exists(LexicalDecl id | apiName(id.getALexicalName()) and decl = id.getParent()) and
  not hidden(decl)
}

/**
 * Functions other packages can call: those exported from an entry point, the
 * public members (not `private`, `protected` or `#private`) of exported classes
 * and interfaces, and functions in exported object literals.
 */
query predicate public(string id) {
  exists(Function f, AstNode decl | declares(f, decl, _) and not hidden(decl) and id = fid(f) |
    apiDecl(decl)
    or
    exists(MemberDeclaration m, ClassOrInterface t | m = decl and t = m.getDeclaringType() |
      m.isPublic() and
      (apiDecl(t) or apiDecl(any(VariableDeclarator d | d.getInit().getUnderlyingValue() = t)))
    )
    or
    apiDecl(objectRoot(decl.(ValueProperty).getObjectExpr(), _))
  )
}

/**
 * `implId` overrides or implements `superId`, so a call to `superId` may run
 * it: through `extends` and `implements` clauses, not structural typing.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(MemberDeclaration impl, MemberDeclaration sup, Function fi, Function fs |
    sup.getDeclaringType() = superType+(impl.getDeclaringType()) and
    memberName(sup) = memberName(impl) and
    sup.getStaticAsBool() = impl.getStaticAsBool() and
    not impl instanceof ConstructorDeclaration and
    declares(fi, impl, _) and
    declares(fs, sup, _) and
    implId = fid(fi) and
    superId = fid(fs) and
    superGrp = grp(fs.getFile()) and
    superLabel = label(fs)
  )
}
