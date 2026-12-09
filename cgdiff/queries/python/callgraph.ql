/**
 * @name Normalized call graph (Python)
 * @description Source functions and call edges resolved by the dataflow call graph, in the cgdiff schema.
 * @kind table
 * @id cgdiff/python/callgraph
 */

import python
import semmle.python.ApiGraphs
import semmle.python.dataflow.new.DataFlow
private import semmle.python.dataflow.new.internal.DataFlowDispatch as Dispatch

/** A regular package's dotted name, from the outermost enclosing regular package. */
string packageName(Folder f) {
  exists(f.getFile("__init__.py")) and
  if exists(f.getParent().getFile("__init__.py"))
  then result = packageName(f.getParent()) + "." + f.getBaseName()
  else result = f.getBaseName()
}

/**
 * The dotted path an import would use. Files outside regular packages use
 * their path instead: CodeQL's own module names for them depend on which
 * imports exist, so they would change with unrelated edits.
 */
string moduleName(File f) {
  f.getBaseName() = "__init__.py" and result = packageName(f.getParent())
  or
  f.getBaseName() != "__init__.py" and result = packageName(f.getParent()) + "." + f.getStem()
  or
  not exists(packageName(f.getParent())) and
  result = f.getRelativePath().regexpReplaceAll("\\.py$", "").replaceAll("/", ".")
}

/** A module, or a class nested only in classes: the scopes whose functions have stable names. */
predicate namespace(Scope s) { s instanceof Module or namespace(s.(Class).getEnclosingScope()) }

/** A `def` in a module or class body. Lambdas, comprehensions and nested defs are not. */
predicate named(Function f) {
  namespace(f.getEnclosingScope()) and f.getDefinition() instanceof FunctionExpr
}

/** The named function that owns code in `s`, since nested functions have no stable name. */
Function owner(Scope s) {
  if named(s.(Function)) then result = s else result = owner(s.getEnclosingScope())
}

string grp(Function f) { result = moduleName(f.getEnclosingModule().getFile()) }

/** `Class.method` or `function`, as `__qualname__` gives it. */
string label(Function f) { result = f.getQualifiedName() }

string fid(Function f) { result = grp(f) + "." + label(f) }

int startLine(Function f) {
  result =
    min(int l |
      l = f.getLocation().getStartLine() or l = f.getADecorator().getLocation().getStartLine()
    )
}

int endLine(Function f) { result = max(AstNode n | f.contains(n) | n.getLocation().getEndLine()) }

/**
 * `@overload` stubs, a property's getter and setter, and conditional
 * definitions share a name, so they are one function spanning all of them.
 */
query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(Function f |
    named(f) and
    id = fid(f) and
    g = grp(f) and
    l = label(f) and
    file = f.getLocation().getFile().getRelativePath()
  ) and
  startLine = min(Function f | named(f) and fid(f) = id | startLine(f)) and
  endLine = max(Function f | named(f) and fid(f) = id | endLine(f))
}

/** The class a property's getter is annotated to return. */
Class propertyType(Function getter) {
  (
    Dispatch::hasPropertyDecorator(getter) or
    getter.getADecorator().(Name).getId() = "cached_property" or
    getter.getADecorator().(Attribute).getName() = "cached_property"
  ) and
  getter.getDefinition().(FunctionExpr).getReturns() = Dispatch::classTracker(result).asExpr()
}

/**
 * The method the attribute read `attr` names: on `self` or `cls`, on a class
 * or instance the call graph tracks, and on two kinds of object the call
 * graph does not follow: `self` inside a nested function or lambda, and the
 * value of a property annotated to return a class.
 */
Function methodRead(AttrNode attr) {
  exists(string name, Class cls, DataFlow::Node obj | attr.getObject(name) = obj.asCfgNode() |
    obj in [Dispatch::selfTracker(cls), Dispatch::clsArgumentTracker(cls)] and
    result = Dispatch::findFunctionAccordingToMro(Dispatch::getADirectSubclass*(cls), name)
    or
    (
      obj in [Dispatch::classInstanceTracker(cls), Dispatch::classTracker(cls)]
      or
      exists(DataFlow::LocalSourceNode prop |
        cls = propertyType(methodRead(prop.asCfgNode())) and prop.flowsTo(obj)
      )
    ) and
    result = Dispatch::findFunctionAccordingToMroKnownStartingClass(cls, name)
  )
  or
  exists(Function method, string name |
    named(method) and
    not Dispatch::isStaticmethod(method) and
    attr.getObject(name).(NameNode).uses(method.getArg(0).(Name).getVariable()) and
    attr.getScope() != method and
    result = Dispatch::findFunctionAccordingToMro(method.getScope(), name)
  )
}

/**
 * Functions `site` may run or refers to: the targets of a call, and a
 * function or method read without a call, as a callback or a property.
 */
Function siteTarget(ControlFlowNode site) {
  Dispatch::resolveCall(site, result, _)
  or
  not Dispatch::resolveCall(site, _, _) and result = methodRead(site.(CallNode).getFunction())
  or
  site.isLoad() and
  not site = any(CallNode c).getFunction() and
  (
    result = methodRead(site)
    or
    // By its global name: the tracker also follows functions into parameters.
    site.(NameNode).isGlobal() and
    site.(NameNode).getId() = result.getName() and
    site = Dispatch::functionTracker(result).asCfgNode()
  )
}

/**
 * The static target of `site`. `self.m()` resolves to `m` and to its
 * overrides in subclasses; only the overridden method is kept, and
 * `overrides` leads to the rest, as for interface calls in other languages.
 */
Function target(ControlFlowNode site) {
  result = siteTarget(site) and
  not Dispatch::DuckTyping::overridesMethod(result, _, siteTarget(site))
}

/** A top-level package or module in the source. */
predicate localTopLevel(string name) {
  name = moduleName(any(File f)).regexpReplaceAll("\\..*", "")
}

/**
 * A call to an imported library's function or class, by its dotted path
 * (`asyncio.sleep`), split at the longest prefix that is an imported module.
 */
predicate libraryCall(CallNode call, string g, string l) {
  exists(API::Node callee, string path, string dotted |
    call = callee.getACall().asCfgNode() and
    path = callee.getPath() and
    dotted =
      path.regexpCapture("moduleImport\\(\"([^\"]+)\"\\)((\\.getMember\\(\"[^\"]+\"\\))+)", 1) + "." +
        path.regexpCapture("moduleImport\\(\"([^\"]+)\"\\)((\\.getMember\\(\"[^\"]+\"\\))+)", 2)
            .regexpReplaceAll("\\.getMember\\(\"([^\"]+)\"\\)", ".$1")
            .suffix(1) and
    not dotted.matches("builtins.%") and
    not localTopLevel(dotted.regexpReplaceAll("\\..*", "")) and
    g =
      max(string m |
        m = any(ImportExpr e).getAnImportedModuleName() and dotted.matches(m + ".%")
      |
        m order by m.length()
      ) and
    l = dotted.suffix(g.length() + 1)
  )
}

/**
 * Calls the dataflow call graph resolves (through imports, on `self` and
 * `cls`, on parameters annotated with a class, on `super()`, and to classes,
 * which run `__init__`), and functions and methods read without a call, such
 * as callbacks and properties. Calls into libraries are named by import path.
 */
query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(ControlFlowNode site |
    callerId = fid(owner(site.getScope())) and
    file = site.getLocation().getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  |
    exists(Function callee | callee = owner(target(site)) |
      calleeId = fid(callee) and
      calleeGrp = grp(callee) and
      calleeLabel = label(callee)
    )
    or
    not exists(target(site)) and
    (
      libraryCall(site, calleeGrp, calleeLabel)
      or
      // A class with no `__init__` in the source, such as a dataclass, runs a
      // generated or inherited one, as Java's default constructors.
      exists(Class cls |
        site.(CallNode).getFunction() = Dispatch::classTracker(cls).asCfgNode() and
        namespace(cls) and
        calleeGrp = moduleName(cls.getEnclosingModule().getFile()) and
        calleeLabel = cls.getQualifiedName() + ".__init__"
      )
    ) and
    calleeId = calleeGrp + "." + calleeLabel
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(Module m).getFile().getRelativePath() }

/** Not underscore-prefixed, or a special method such as `__init__`, which callers reach implicitly. */
bindingset[name]
predicate publicName(string name) { not name.matches("\\_%") or name.regexpMatch("__.+__") }

/** No component of the module's dotted path starts with an underscore. */
predicate publicModule(Module m) { not moduleName(m.getFile()).regexpMatch("(.*\\.)?_.*") }

/** `value` is bound to `name` at the top level of `m`, by an import or an assignment. */
predicate binds(Module m, string name, Expr value) {
  exists(Alias a |
    a.getAsname().(Name).getId() = name and
    a.getValue() = value and
    value.getScope() = m
  )
  or
  exists(AssignStmt s |
    s.getScope() = m and
    s.getATarget().(Name).getId() = name and
    s.getValue() = value
  )
}

predicate declaresAll(Module m) {
  exists(AssignStmt s | s.getScope() = m and s.getATarget().(Name).getId() = "__all__")
}

predicate inAll(Module m, string name) {
  exists(AssignStmt s | s.getScope() = m and s.getATarget().(Name).getId() = "__all__" |
    name = [s.getValue().(List).getAnElt(), s.getValue().(Tuple).getAnElt()].(StringLiteral).getText()
  )
}

/** The first component of the module path of the module holding `s`. */
string topLevel(Scope s) {
  result = moduleName(s.getEnclosingModule().getFile()).regexpReplaceAll("\\..*", "")
}

/**
 * A value a public module exports under a public name: the names in its
 * `__all__`, or without `__all__`, the names a package `__init__.py` imports
 * and the names any module assigns. Only the module's own top-level package
 * counts, so that test helpers re-exporting library classes do not make them
 * public.
 */
predicate exported(Expr value, string top) {
  exists(Module m, string name | publicModule(m) and binds(m, name, value) and top = topLevel(m) |
    publicName(name) and
    if declaresAll(m)
    then inAll(m, name)
    else (m.getFile().getBaseName() = "__init__.py" or not value instanceof ImportMember)
  )
}

/** A class code outside the repository can name, directly or through a re-export. */
predicate exposedClass(Class c) {
  publicName(c.getName()) and
  (
    c.getEnclosingScope() instanceof Module and publicModule(c.getEnclosingModule())
    or
    exposedClass(c.getEnclosingScope())
  )
  or
  exists(Expr e | exported(e, topLevel(c)) and Dispatch::classTracker(c).asExpr() = e)
}

/**
 * Functions code outside the repository can call: public functions of public
 * modules, public methods of exposed classes, and functions a public module
 * re-exports.
 */
query predicate public(string id) {
  exists(Function f | named(f) and id = fid(f) |
    publicName(f.getName()) and
    (
      f.getEnclosingScope() instanceof Module and publicModule(f.getEnclosingModule())
      or
      exposedClass(f.getScope())
    )
    or
    exists(Expr e | exported(e, topLevel(f)) and Dispatch::functionTracker(f).asExpr() = e)
  )
}

/**
 * `implId` overrides `superId`, the nearest method of that name in a base
 * class, so a call to `superId` may run it. Constructing the base class does
 * not run a subclass's constructor, so constructors are left out.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(Function impl, Function sup, Class cls |
    named(impl) and
    impl.getScope() = cls and
    not impl.getName() = ["__init__", "__new__"] and
    sup = Dispatch::findFunctionAccordingToMro(Dispatch::getADirectSuperclass(cls), impl.getName()) and
    named(sup) and
    implId = fid(impl) and
    superId = fid(sup) and
    superGrp = grp(sup) and
    superLabel = label(sup)
  )
}
