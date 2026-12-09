/**
 * @name Normalized call graph (Java)
 * @description Source callables and statically resolved call edges in the cgdiff schema.
 * @kind table
 * @id cgdiff/java/callgraph
 */

import java

/**
 * The named callable that owns `c`. Lambdas, method references and anonymous
 * classes are all anonymous classes in the CodeQL model, and their synthetic
 * names (`Foo$1`) shift whenever an earlier one is added, so their calls are
 * attributed to the method that creates them.
 */
Callable owner(Callable c) {
  if c.getDeclaringType() instanceof AnonymousClass
  then result = owner(c.getDeclaringType().(AnonymousClass).getClassInstanceExpr().getEnclosingCallable())
  else
    if c.getDeclaringType() instanceof LocalClassOrInterface
    then
      result =
        owner(c.getDeclaringType().(LocalClassOrInterface).getLocalTypeDeclStmt().getEnclosingCallable())
    else result = c
}

string grp(Callable c) { result = c.getDeclaringType().getSourceDeclaration().getPackage().getName() }

/** `Outer.Inner.name(String,int)`; overloads stay distinct. */
string label(Callable c) {
  exists(Callable s | s = c.getSourceDeclaration() |
    result = s.getDeclaringType().getSourceDeclaration().getNestedName().replaceAll("$", ".") + "." +
        s.getStringSignature().replaceAll(" ", "")
  )
}

string fid(Callable c) { result = grp(c) + "." + label(c) }

query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(Callable c |
    c.fromSource() and
    c = owner(c) and
    not c.isCompilerGenerated() and
    id = fid(c) and
    g = grp(c) and
    l = label(c) and
    file = c.getFile().getRelativePath() and
    startLine = c.getLocation().getStartLine() and
    (
      endLine = c.getBody().getLocation().getEndLine()
      or
      not exists(c.getBody()) and endLine = c.getLocation().getEndLine()
    )
  )
}

query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Expr site, Callable callee |
    (
      callee = site.(Call).getCallee() and
      // Creating a lambda or anonymous class is not itself a call.
      not callee.getDeclaringType() instanceof AnonymousClass
      or
      callee = site.(MemberRefExpr).getReferencedCallable()
    ) and
    callerId = fid(owner(site.getEnclosingCallable())) and
    calleeId = fid(callee) and
    calleeGrp = grp(callee) and
    calleeLabel = label(callee) and
    file = site.getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) {
  exists(CompilationUnit cu | cu.fromSource() and path = cu.getFile().getRelativePath())
}

/** Public, and nested only in public types. */
predicate visible(RefType t) {
  t.isPublic() and
  (not t instanceof NestedType or visible(t.(NestedType).getEnclosingType()))
}

/**
 * Callables other code can call: public members of visible types outside
 * `internal` packages, which by convention are not API.
 */
query predicate public(string id) {
  exists(Callable c, RefType t |
    c.fromSource() and
    c.isPublic() and
    t = c.getDeclaringType() and
    visible(t) and
    not t.getPackage().getName().regexpMatch("(.*\\.)?internal(\\..*)?") and
    id = fid(c)
  )
}

/**
 * `implId` overrides or implements `superId`, so a call to `superId` may run
 * it. Anonymous classes and lambdas are left out: their code is attributed
 * to the method that creates them, which does not override anything.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(Method impl, Method sup |
    impl.fromSource() and
    impl = owner(impl) and
    impl.overrides(sup) and
    implId = fid(impl) and
    superId = fid(sup) and
    superGrp = grp(sup) and
    superLabel = label(sup)
  )
}
