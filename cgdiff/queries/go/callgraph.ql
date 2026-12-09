/**
 * @name Normalized call graph (Go)
 * @description Source functions and statically resolved call edges in the cgdiff schema.
 * @kind table
 * @id cgdiff/go/callgraph
 */

import go

/**
 * The top-level declaration that owns `n`. Calls inside closures are attributed
 * to the declaring function because func literals have no stable name.
 */
FuncDecl owner(AstNode n) {
  result = n.getEnclosingFunction()
  or
  result = owner(n.getEnclosingFunction().(FuncLit))
}

/** Package path; methods use their receiver's package. */
string grp(Function f) {
  result = f.(Method).getReceiverBaseType().(DefinedType).getPackage().getPath()
  or
  not f instanceof Method and result = f.getPackage().getPath()
}

/** `Name` or `Type.Name`. Pointer and value receivers share one identity. */
string label(Function f) {
  result = f.(Method).getReceiverBaseType().(DefinedType).getName() + "." + f.getName()
  or
  not f instanceof Method and result = f.getName()
}

string fid(Function f) { result = grp(f) + "." + label(f) }

/**
 * Declared functions, and interface methods at their line in the interface.
 * Interface methods are often the public API that changed code is reached
 * from, as Java's abstract methods are.
 */
query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(AstNode d, Function f |
    (
      f.getFuncDecl() = d
      or
      f.(Method).isInterfaceMethod() and d.(MethodSpec).getNameExpr() = f.getDeclaration()
    ) and
    id = fid(f) and
    g = grp(f) and
    l = label(f) and
    file = d.getFile().getRelativePath() and
    startLine = d.getLocation().getStartLine() and
    endLine = d.getLocation().getEndLine()
  )
}

/**
 * Calls use the static target, so a call through an interface points at the
 * interface method. Function values (`h.handle` passed as a callback) are
 * included as references, since they are how Go wires up handlers.
 */
query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Expr site, Function callee |
    (
      site.(CallExpr).getTarget() = callee
      or
      site = callee.getAReference() and not site = any(CallExpr c).getCalleeExpr()
    ) and
    not callee instanceof BuiltinFunction and
    callerId = fid(owner(site).getFunction()) and
    calleeId = fid(callee) and
    calleeGrp = grp(callee) and
    calleeLabel = label(callee) and
    file = site.getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(GoFile f).getRelativePath() }

bindingset[name]
predicate isExported(string name) { name.regexpMatch("\\p{Lu}.*") }

/** Not under an `internal` directory, so importable by other modules. */
bindingset[path]
predicate importable(string path) { not path.regexpMatch("(.*/)?internal(/.*)?") }

/**
 * Types that other modules can name: exported types of importable packages,
 * and types an importable package re-exports as `type Name = internal.Type`.
 */
predicate exposedType(DefinedType t) {
  isExported(t.getName()) and importable(t.getPackage().getPath())
  or
  exists(AliasSpec a |
    isExported(a.getName()) and
    importable(a.getFile().getRelativePath()) and
    a.getRhsType() = t
  )
}

/**
 * Functions other modules can call: exported functions of importable
 * packages, exported methods of exposed types (interface methods included),
 * and functions re-exported as `var Name = internal.Func`.
 */
query predicate public(string id) {
  exists(Function f | id = fid(f) |
    isExported(f.getName()) and
    (
      not f instanceof Method and importable(f.getPackage().getPath())
      or
      exposedType(f.(Method).getReceiverBaseType())
    )
    or
    exists(ValueSpec v |
      isExported(v.getAName()) and
      importable(v.getFile().getRelativePath()) and
      v.getAnInit() = f.getAReference()
    )
  )
}

/**
 * `implId` implements the interface method `superId`, so a call to the
 * interface method may run it. Only interfaces declared in the source are
 * kept: implementations of `error` or `fmt.Stringer` would tie every
 * `err.Error()` call to every error type.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(Method impl, Method iface |
    iface.isInterfaceMethod() and
    exists(iface.getDeclaration().getFile().getRelativePath()) and
    impl.implements(iface) and
    exists(impl.getFuncDecl()) and
    implId = fid(impl) and
    superId = fid(iface) and
    superGrp = grp(iface) and
    superLabel = label(iface)
  )
}
