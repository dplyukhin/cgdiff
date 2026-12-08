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

query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(FuncDecl d, Function f |
    f.getFuncDecl() = d and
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
