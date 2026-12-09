/**
 * @name Normalized call graph (C#)
 * @description Source members and statically resolved call edges in the cgdiff schema.
 * @kind table
 * @id cgdiff/csharp/callgraph
 */

import csharp

/**
 * A member cgdiff shows as a function. A property, indexer or event is one
 * function for all its accessors, as `x.Name` is one member to a reader.
 */
class Fn extends Member {
  Fn() {
    this instanceof Method or
    this instanceof Constructor or
    this instanceof Destructor or
    this instanceof Operator or
    this instanceof DeclarationWithAccessors
  }
}

/**
 * The function that owns code in `c`. Lambdas and local functions belong to
 * the member that declares them, because anonymous functions have no stable
 * name, and accessors belong to their property, indexer or event.
 */
Fn owner(Callable c) {
  result = owner(c.(AnonymousFunctionExpr).getEnclosingCallable())
  or
  result = owner(c.(LocalFunction).getEnclosingCallable())
  or
  result = c.(Accessor).getDeclaration()
  or
  result = c
}

/** The field or property whose initializer contains `site`. */
Assignable initialized(Expr site) {
  site.getParent*() = result.(Field).getInitializer() or
  site.getParent*() = result.(Property).getInitializer()
}

/**
 * The function that owns call site `site`. Initializers run in synthesized
 * constructors, so a property initializer is attributed to its property and
 * a field initializer to nothing.
 */
Fn siteOwner(Expr site) {
  result = initialized(site)
  or
  not exists(initialized(site)) and result = owner(site.getEnclosingCallable())
}

/** The namespace; types outside any are grouped as `global`, after C#'s `global::`. */
string grp(Fn f) {
  exists(Namespace ns | ns = f.getDeclaringType().getNamespace() |
    if ns.isGlobalNamespace() then result = "global" else result = ns.getFullName()
  )
}

/** `<T,U>` for a generic declaration, so `M()` and `M<T>()` stay distinct. */
string typeParams(Declaration d) {
  if d instanceof UnboundGeneric
  then
    result =
      "<" +
        concat(int i, TypeParameter p |
          p = d.(UnboundGeneric).getTypeParameter(i)
        |
          p.getName(), "," order by i
        ) + ">"
  else result = ""
}

/** `Outer.Inner<T>`, with type parameter names rather than arguments. */
string typeName(ValueOrRefType t) {
  exists(string own | own = t.getUndecoratedName() + typeParams(t) |
    if exists(t.getDeclaringType())
    then result = typeName(t.getDeclaringType()) + "." + own
    else result = own
  )
}

bindingset[s]
string compact(string s) { result = s.replaceAll(", ", ",") }

/** `t` by simple name, or by namespace-qualified name when `qualified`. */
bindingset[qualified]
string typeString(Type t, boolean qualified) {
  qualified = false and result = compact(t.toStringWithTypes())
  or
  qualified = true and
  exists(string q, string n, string full |
    t.hasFullyQualifiedName(q, n) and
    if q = "" then full = n else full = q + "." + n
  |
    // Nested types are `Outer+Inner` in qualified names.
    result = compact(full).replaceAll("+", ".")
  )
  or
  qualified = true and
  not t.hasFullyQualifiedName(_, _) and
  result = compact(t.toStringWithTypes())
}

string modifier(Parameter p) {
  if p.isOut()
  then result = "out "
  else
    if p.isRef()
    then result = "ref "
    else
      if p.isIn()
      then result = "in "
      else result = ""
}

bindingset[qualified]
string paramList(Parameterizable p, boolean qualified) {
  result =
    concat(int i, Parameter x |
      x = p.getParameter(i)
    |
      modifier(x) + typeString(x.getType(), qualified), "," order by i
    )
}

/** `IFoo.` for an explicit interface implementation, which may sit beside a same-named member. */
string explicitPrefix(Fn f) {
  if f.(Virtualizable).implementsExplicitInterface()
  then result = typeString(f.(Virtualizable).getExplicitlyImplementedInterface(), false) + "."
  else result = ""
}

bindingset[qualified]
string memberName(Fn f, boolean qualified) {
  exists(string ps | ps = paramList(f, qualified) |
    f instanceof Method and
    result = explicitPrefix(f) + f.getUndecoratedName() + typeParams(f) + "(" + ps + ")"
    or
    f instanceof InstanceConstructor and
    result = f.getDeclaringType().getUndecoratedName() + "(" + ps + ")"
    or
    exists(string op |
      f instanceof ImplicitConversionOperator and
      op = "implicit operator " + typeString(f.(Operator).getReturnType(), qualified)
      or
      f instanceof ExplicitConversionOperator and
      op = "explicit operator " + typeString(f.(Operator).getReturnType(), qualified)
      or
      f instanceof Operator and
      not f instanceof ConversionOperator and
      op = "operator " + f.getName()
    |
      result = op + "(" + ps + ")"
    )
    or
    f instanceof Indexer and result = explicitPrefix(f) + "this[" + ps + "]"
  )
  or
  f instanceof StaticConstructor and
  result = "static " + f.getDeclaringType().getUndecoratedName() + "()"
  or
  f instanceof Destructor and result = "~" + f.getDeclaringType().getUndecoratedName() + "()"
  or
  (f instanceof Property or f instanceof Event) and
  result = explicitPrefix(f) + f.getName()
}

string shortLabel(Fn u) { result = typeName(u.getDeclaringType()) + "." + memberName(u, false) }

/**
 * `Outer.Inner.Name(string,int)`; overloads stay distinct. Constructed
 * generics (`List<int>.Add`) share the label of their declaration. Overloads
 * whose parameter types differ only in namespace use qualified type names.
 */
string label(Fn f) {
  exists(Fn u | u = f.getUnboundDeclaration() |
    if
      exists(Fn v |
        v.isUnboundDeclaration() and
        v != u and
        v.getDeclaringType() = u.getDeclaringType() and
        shortLabel(v) = shortLabel(u)
      )
    then result = typeName(u.getDeclaringType()) + "." + memberName(u, true)
    else result = shortLabel(u)
  )
}

string fid(Fn f) { result = grp(f) + "." + label(f) }

/**
 * `EqualityContract`, `==` and `!=`, which the compiler adds to a record
 * without marking them generated. They share the location of the record's
 * name, as the primary constructor does, and no declared member can.
 */
predicate synthesizedRecordMember(Fn f) {
  f.getDeclaringType() instanceof RecordType and
  not f instanceof PrimaryConstructor and
  exists(Fn other, Location l, Location o |
    other != f and
    other.getDeclaringType() = f.getDeclaringType() and
    l = f.getLocation() and
    o = other.getLocation() and
    l.getFile() = o.getFile() and
    l.getStartLine() = o.getStartLine() and
    l.getStartColumn() = o.getStartColumn()
  )
}

/** Members declared in the source. */
predicate isFunction(Fn f) {
  f.isSourceDeclaration() and
  not f.isCompilerGenerated() and
  not f instanceof ObjectInitMethod and
  not f.getDeclaringType() instanceof AnonymousClass and
  not synthesizedRecordMember(f)
}

/** Locations that make up `f`'s declaration; its own location is only its name. */
Location part(Fn f) {
  result = f.getLocation() or
  result = f.(Callable).getBody().getLocation() or
  result = f.(Parameterizable).getAParameter().getLocation() or
  result = f.(DeclarationWithAccessors).getAnAccessor().getLocation() or
  result = f.(DeclarationWithAccessors).getAnAccessor().getBody().getLocation() or
  result = f.(DeclarationWithGetSetAccessors).getExpressionBody().getLocation() or
  result = f.(Property).getInitializer().getLocation()
}

query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(Fn f, File source |
    isFunction(f) and
    id = fid(f) and
    g = grp(f) and
    l = label(f) and
    source = f.getLocation().getFile() and
    file = source.getRelativePath() and
    startLine = f.getLocation().getStartLine() and
    endLine = max(Location p | p = part(f) and p.getFile() = source | p.getEndLine())
  )
}

/**
 * The function `site` runs, by its static target. Calls the compiler inserts
 * (`base()`, `ToString()` in interpolated strings, a collection initializer's
 * `Add`) have no call site to show, and `nameof(x.M)` runs nothing.
 */
Fn target(Expr site) {
  (
    result = site.(AccessorCall).getTarget().getDeclaration()
    or
    not site instanceof AccessorCall and result = site.(Call).getTarget()
    or
    result = site.(MethodAccess).getTarget()
  ) and
  not site.isImplicit() and
  not site.getParent+() instanceof NameOfExpr
}

/**
 * Calls use the static target, so a call through an interface points at the
 * interface method. Property, indexer and event accesses call their accessors,
 * and method groups passed as delegates (`items.Select(Parse)`) are included
 * as references.
 */
query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Expr site, Fn caller, Fn callee |
    callee = target(site) and
    not callee.getDeclaringType() instanceof AnonymousClass and
    caller = siteOwner(site) and
    isFunction(caller) and
    callerId = fid(caller) and
    calleeId = fid(callee) and
    calleeGrp = grp(callee) and
    calleeLabel = label(callee) and
    file = site.getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(SourceFile f).getRelativePath() }

/** Public, and nested only in public types. */
predicate visible(ValueOrRefType t) {
  t.isPublic() and
  (not exists(t.getDeclaringType()) or visible(t.getDeclaringType()))
}

/**
 * Members other assemblies can call: public members of visible types, and
 * explicit implementations of visible interfaces. Namespaces with an
 * `Internal` segment are left out: by .NET convention their public types are
 * not API.
 */
query predicate public(string id) {
  exists(Fn f |
    isFunction(f) and
    f.isPublic() and
    visible(f.getDeclaringType()) and
    (
      not f.(Virtualizable).implementsExplicitInterface() or
      visible(f.(Virtualizable).getExplicitlyImplementedInterface())
    ) and
    not f.getDeclaringType().getNamespace().getFullName().regexpMatch("(.*\\.)?Internal(\\..*)?") and
    id = fid(f)
  )
}

/**
 * `implId` overrides or implements `superId`, so a call to `superId` may run
 * it. Interface implementations count whether implicit or explicit.
 */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(Fn impl, Fn sup |
    isFunction(impl) and
    sup = [impl.(Overridable).getOverridee(), impl.(Overridable).getImplementee()] and
    implId = fid(impl) and
    superId = fid(sup) and
    superGrp = grp(sup) and
    superLabel = label(sup)
  )
}
