/**
 * @name Normalized call graph (Ruby)
 * @description Source methods and the call edges CodeQL's Ruby call graph resolves, in the cgdiff schema.
 * @kind table
 * @id cgdiff/ruby/callgraph
 */

import codeql.ruby.AST
private import codeql.ruby.ast.internal.TreeSitter
private import codeql.ruby.dataflow.internal.DataFlowDispatch as Dispatch

/**
 * A `def` inside another method, directly or in a block such as
 * `Class.new do ... end`. It belongs to an anonymous class or to whatever
 * object the enclosing method runs it on, so it has no stable name and its
 * calls are attributed to the enclosing method.
 */
predicate nested(MethodBase m) { exists(m.getEnclosingMethod()) }

MethodBase owner(MethodBase m) {
  if nested(m) then result = owner(m.getEnclosingMethod()) else result = m
}

/**
 * `Foo::Bar` for `Bar = Data.define(:a) do ... end` in `Foo`: the block is the
 * body of the class bound to that constant. Here and below, a module reachable
 * by several qualified names (through `include`) is named by the shortest.
 */
string blockConstant(Callable b) {
  result =
    min(string q |
      exists(ConstantAssignment c |
        b = c.getParent().(AssignExpr).getRightOperand().(MethodCall).getBlock() and
        q = c.getAQualifiedName()
      )
    |
      q order by q.length(), q
    )
}

/** The qualified name of the module whose methods the scope `s` defines, if any. */
string scopeModule(Scope s) {
  result = blockConstant(s)
  or
  s instanceof Callable and not exists(blockConstant(s)) and result = scopeModule(s.getOuterScope())
  or
  result =
    min(string q | q = s.(Namespace).getModule().getQualifiedName() | q order by q.length(), q)
  or
  // A namespace CodeQL cannot resolve, such as `class Foo::Bar` with `Foo` unknown.
  exists(Namespace n | n = s and not exists(n.getModule().getQualifiedName()) |
    result = scopeModule(n.getOuterScope()) + "::" + n.getName()
    or
    n.getOuterScope() instanceof Toplevel and result = n.getName()
  )
  or
  // `class << self` (or `class << Foo`)
  exists(Expr v | v = s.(SingletonClass).getValue() |
    result = constantName(v)
    or
    not exists(constantName(v)) and result = scopeModule(s.getOuterScope())
  )
}

string constantName(Expr e) {
  result = min(string q | q = e.(ConstantReadAccess).getAQualifiedName() | q order by q.length(), q)
}

/** The qualified name of the module `m` is defined on; none for a top-level method. */
string ns(MethodBase m) {
  exists(Expr o | o = m.(SingletonMethod).getObject() |
    result = constantName(o)
    or
    not exists(constantName(o)) and result = scopeModule(m.getOuterScope())
  )
  or
  m instanceof Method and result = scopeModule(m.getOuterScope())
}

/** `def self.f`, `def Foo.f`, or a method in `class << self`. */
predicate singleton(MethodBase m) {
  m instanceof SingletonMethod or m.getEnclosingModule() instanceof SingletonClass
}

/**
 * The namespace around the method's module (`Temporalio::Client` for
 * `Temporalio::Client::Schedule`). Top-level modules, such as test classes,
 * and methods outside any module are grouped by file: the global namespace is
 * not a unit a reader would recognize.
 */
string grp(MethodBase m) {
  result = ns(m).regexpCapture("(.*)::[^:]+", 1)
  or
  not ns(m).matches("%::%") and result = m.getFile().getRelativePath()
}

/** `Class.name` for instance methods, `Class.self.name` for singleton methods. */
string label(MethodBase m) {
  exists(string prefix |
    prefix = ns(m).regexpCapture("(?:.*::)?([^:]+)", 1) + "."
    or
    not exists(ns(m)) and prefix = ""
  |
    if singleton(m) then result = prefix + "self." + m.getName() else result = prefix + m.getName()
  )
}

string fid(MethodBase m) { result = grp(m) + "." + label(m) }

predicate function(MethodBase m) { exists(m.getFile().getRelativePath()) and not nested(m) }

query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(MethodBase m |
    function(m) and
    id = fid(m) and
    g = grp(m) and
    l = label(m) and
    file = m.getFile().getRelativePath() and
    startLine = m.getLocation().getStartLine() and
    endLine = m.getLocation().getEndLine()
  )
}

/**
 * Targets come from CodeQL's dispatch library, which tracks module and
 * instance types through local flow and calls, and adds `initialize` as the
 * target of `Foo.new`. Calls of blocks and lambdas (`yield`, `block.call`) are
 * left out: their code already belongs to the method that created them.
 */
predicate target(Call call, MethodBase callee) {
  callee = call.getATarget()
  or
  exists(Dispatch::DataFlowCall c |
    c.asCall().getExpr() = call and
    callee = Dispatch::viableCallable(c).asCfgScope()
  )
}

query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Call site, MethodBase caller, MethodBase callee |
    target(site, callee) and
    caller = owner(site.getEnclosingMethod()) and
    function(callee) and
    callerId = fid(caller) and
    calleeId = fid(callee) and
    calleeGrp = grp(callee) and
    calleeLabel = label(callee) and
    file = site.getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(RubyFile f).getRelativePath() }

/** A method, class, module or constant assignment, which YARD may document. */
class Documented extends AstNode {
  Documented() {
    this instanceof MethodBase or this instanceof Namespace or this instanceof AssignExpr
  }
}

/** A comment in the block of comment lines directly above `n`. */
Ruby::Comment doc(Documented n) {
  result.getLocation().getFile() = n.getFile() and
  (
    result.getLocation().getStartLine() = n.getLocation().getStartLine() - 1
    or
    result.getLocation().getStartLine() = doc(n).getLocation().getStartLine() - 1
  )
}

/** YARD's markers for API that is public in Ruby but not meant for users. */
predicate yardHidden(Documented n) {
  doc(n).getValue().matches(["%@!visibility private%", "%@api private%"])
}

/** Qualified names of modules that are not API: YARD-hidden, or `private_constant`. */
string hiddenModule() {
  exists(Namespace n | yardHidden(n) and result = n.getModule().getQualifiedName())
  or
  exists(ConstantAssignment c | yardHidden(c.getParent()) and result = c.getAQualifiedName())
  or
  exists(MethodCall pc, Namespace n |
    pc.getMethodName() = "private_constant" and
    n = pc.getEnclosingModule() and
    result =
      n.getModule().getQualifiedName() + "::" +
        pc.getAnArgument().getConstantValue().getStringlikeValue()
  )
}

/**
 * Methods code outside the gem can call: public methods (CodeQL applies
 * `private`/`protected` sections, `private :name`, `private def` and
 * `private_class_method`) of modules outside `Internal` namespaces, minus
 * those YARD hides. `initialize` counts, since `new` calls it.
 */
query predicate public(string id) {
  exists(MethodBase m, string ns |
    function(m) and
    ns = ns(m) and
    (m.isPublic() or m.getName() = "initialize") and
    not ns.regexpMatch("(.*::)?Internal(::.*)?") and
    not yardHidden(m) and
    not exists(string h | h = hiddenModule() | ns = h or ns.matches(h + "::%")) and
    id = fid(m)
  )
}

/**
 * `implId` overrides `superId`: an instance method of a superclass or of an
 * included or prepended module, or a singleton method of a superclass. Ruby
 * has no interfaces; a base method that raises `NotImplementedError` plays
 * that role. `initialize` is left out: `Base.new` never runs a subclass's.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(MethodBase impl, MethodBase sup |
    function(impl) and
    function(sup) and
    impl != sup and
    impl.getName() = sup.getName() and
    impl.getName() != "initialize" and
    exists(Module m, Module a |
      impl = m.getAnOwnInstanceMethod() and
      sup = a.getAnOwnInstanceMethod() and
      a = m.getAnImmediateAncestor+()
      or
      impl = m.getAnOwnSingletonMethod() and
      sup = a.getAnOwnSingletonMethod() and
      a = m.getSuperClass+()
    ) and
    implId = fid(impl) and
    superId = fid(sup) and
    superGrp = grp(sup) and
    superLabel = label(sup)
  )
}
