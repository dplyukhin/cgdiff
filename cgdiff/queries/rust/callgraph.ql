/**
 * @name Normalized call graph (Rust)
 * @description Source functions and statically resolved call edges in the cgdiff schema.
 * @kind table
 * @id cgdiff/rust/callgraph
 */

import rust
private import codeql.rust.internal.PathResolution
private import codeql.rust.elements.internal.ElementImpl::Impl as ElementImpl

/**
 * The function or closure that `n` is directly in. A function that an
 * attribute macro rewrites (`#[tokio::test]`, `#[instrument]`) keeps only
 * its attributes; its rewrite, nested in it, takes its place.
 */
Callable parentCallable(AstNode n) {
  exists(Callable c | c = n.getEnclosingCallable() |
    if c.(Item).hasAttributeMacroExpansion() then result = parentCallable(c) else result = c
  )
}

/**
 * The outermost function around `n`. Closures and async blocks have no name,
 * and functions nested in a body cannot be called from outside it, so their
 * calls belong to it.
 */
Function owner(AstNode n) {
  exists(Callable c | c = parentCallable(n) |
    result = c and not exists(parentCallable(c))
    or
    result = owner(c)
  )
}

/** Functions that get an id: those not nested in another function. */
predicate named(Function f) {
  not exists(parentCallable(f)) and f.hasName() and not f.hasAttributeMacroExpansion()
}

/** The macro call, derive or attribute macro whose expansion holds `n`. */
AstNode invocation(AstNode n) {
  result = ElementImpl::MacroExpansion::getImmediatelyEnclosingMacroInvocation(n)
}

/** A `name!(...)` call of a `macro_rules!` written in the repository. */
predicate repoMacroCall(AstNode m) { exists(m.(MacroCall).resolveMacro().getFile().getRelativePath()) }

/**
 * Code that a macro from elsewhere generated rather than copied from its
 * arguments, such as the internals of `info!`, `select!` or `quote!`.
 */
predicate generated(AstNode n) { n.isFromMacroExpansion() and not repoMacroCall(invocation(n)) }

/** The first item of `original`'s expansion that is of its own kind: the item it rewrites to. */
Item rewriteOf(Item original) {
  exists(MacroItems m | m = original.getAttributeMacroExpansion() |
    result =
      m.getItem(min(int i |
          m.getItem(i) instanceof Function and original instanceof Function
          or
          m.getItem(i) instanceof Impl and original instanceof Impl
          or
          m.getItem(i) instanceof Trait and original instanceof Trait
        ))
  )
}

/**
 * `f` is what an attribute macro (`#[tokio::test]`, `#[async_trait]`) made of
 * a function written as `original`, or a method of the block it made of it.
 */
predicate rewrite(Function f, Item original) {
  f = rewriteOf(original) or assocBlock(f) = rewriteOf(original)
}

/**
 * Functions a macro from elsewhere wrote: derived implementations, code that
 * `include!` brings in (generated protobuf code), and what attribute macros
 * add beside the item they rewrite (`#[automock]`'s mocks).
 */
predicate macroWritten(Function f) {
  exists(AstNode m | m = invocation(f) |
    m instanceof MacroCall and not repoMacroCall(m)
    or
    not m instanceof MacroCall and not rewrite(f, m)
  )
}

/** Functions listed: named, in the repository and written there (by hand or by its own macros). */
predicate listed(Function f) {
  named(f) and
  exists(f.getFile().getRelativePath()) and
  not macroWritten(f)
}

/** The innermost inline `mod m { ... }` around `i`, if any. */
Module innerModule(Item i) {
  result = i.getParentNode+() and
  result.hasItemList() and
  not exists(Module m | m = i.getParentNode+() and m.hasItemList() and m.getParentNode+() = result)
}

/** The inline module or `mod` declaration that `i` is directly in, unless that is a crate root. */
Module declaringModule(Item i) {
  result = innerModule(i)
  or
  not exists(innerModule(i)) and
  exists(SourceFile f | f.getFile() = i.getFile() and fileImport(result, f))
}

/** Every build script is a crate named `build-script-build`, so those go by their file. */
string crateName(Crate c) {
  if c.getName() = "build-script-build"
  then result = c.getLocation().getFile().getRelativePath()
  else result = c.getName()
}

/** Crate and module path of the module that declares `f`, such as `temporalio_sdk::nexus`. */
string modulePath(Function f) {
  exists(Crate c, string p | p = declaringModule(f).getCanonicalPath(c) |
    result = crateName(c) + p.suffix(c.getName().length())
  )
  or
  not exists(declaringModule(f)) and
  exists(Crate c | c.getSourceFile().getFile() = f.getFile() | result = crateName(c))
}

/**
 * A file in several crates (an example's shared module) takes the first path.
 * A file in no crate (not declared with `mod`, or when the workspace could not
 * be loaded) goes by its path.
 */
string grp(Function f) {
  result = min(modulePath(f))
  or
  not exists(modulePath(f)) and result = f.getFile().getRelativePath()
}

/** `a::b::Name<T, U>` as written, without lifetimes. */
language[monotonicAggregates]
string pathText(Path p) {
  exists(PathSegment s, string name, string args | s = p.getSegment() |
    (
      name = s.getIdentifier().getText()
      or
      not exists(s.getIdentifier()) and name = "_"
    ) and
    (
      if exists(s.getGenericArgList().getAGenericArg().(TypeArg))
      then
        args =
          "<" +
            concat(int i, TypeArg a |
              a = s.getGenericArgList().getGenericArg(i)
            |
              typeText(a.getTypeRepr()), ", " order by i
            ) + ">"
      else args = ""
    ) and
    if exists(p.getQualifier())
    then result = pathText(p.getQualifier()) + "::" + name + args
    else result = name + args
  )
}

/** A type as written, for labels. */
language[monotonicAggregates]
string typeText(TypeRepr t) {
  result = pathText(t.(PathTypeRepr).getPath())
  or
  exists(RefTypeRepr r | r = t |
    if r.isMut()
    then result = "&mut " + typeText(r.getTypeRepr())
    else result = "&" + typeText(r.getTypeRepr())
  )
  or
  exists(PtrTypeRepr r | r = t |
    if r.isMut()
    then result = "*mut " + typeText(r.getTypeRepr())
    else result = "*const " + typeText(r.getTypeRepr())
  )
  or
  result = "[" + typeText(t.(SliceTypeRepr).getTypeRepr()) + "]"
  or
  result = "[" + typeText(t.(ArrayTypeRepr).getElementTypeRepr()) + "; _]"
  or
  result = typeText(t.(ParenTypeRepr).getTypeRepr())
  or
  exists(TupleTypeRepr tt | tt = t |
    result =
      "(" + concat(int i, TypeRepr f | f = tt.getField(i) | typeText(f), ", " order by i) + ")"
  )
  or
  result = "dyn " + boundsText(t.(DynTraitTypeRepr).getTypeBoundList())
  or
  result = "impl " + boundsText(t.(ImplTraitTypeRepr).getTypeBoundList())
  or
  not t instanceof PathTypeRepr and
  not t instanceof RefTypeRepr and
  not t instanceof PtrTypeRepr and
  not t instanceof SliceTypeRepr and
  not t instanceof ArrayTypeRepr and
  not t instanceof ParenTypeRepr and
  not t instanceof TupleTypeRepr and
  not t instanceof DynTraitTypeRepr and
  not t instanceof ImplTraitTypeRepr and
  result = "_"
}

language[monotonicAggregates]
string boundsText(TypeBoundList l) {
  result =
    concat(int i, TypeRepr b | b = l.getBound(i).getTypeRepr() | typeText(b), " + " order by i)
}

/**
 * The `impl` or `trait` block that declares `f`, also when a macro expands to
 * the method (`impl X { my_macro!(); }`) or to the whole block.
 */
Item assocBlock(Function f) { result = assocBlockAt(f.getParentNode()) }

Item assocBlockAt(AstNode n) {
  result = n and (n instanceof Impl or n instanceof Trait)
  or
  (n instanceof AssocItemList or n instanceof MacroItems or n instanceof MacroCall) and
  result = assocBlockAt(n.getParentNode())
}

/**
 * `function`, `Type.method` for inherent and trait methods, and
 * `<Type as Trait>.method` for trait implementations, written as in the
 * `impl` line so that `impl From<A> for Foo` and `impl From<B> for Foo`
 * stay apart.
 */
string label(Function f) {
  exists(string name | name = f.getName().getText() |
    exists(Impl i | i = assocBlock(f) |
      if i.hasTraitTy()
      then result = "<" + typeText(i.getSelfTy()) + " as " + typeText(i.getTraitTy()) + ">." + name
      else (
        // Inherent impls are for local types: `impl<T> Foo<T>` is `Foo`.
        result = i.getSelfTy().(PathTypeRepr).getPath().getText() + "." + name
        or
        not i.getSelfTy() instanceof PathTypeRepr and
        result = typeText(i.getSelfTy()) + "." + name
      )
    )
    or
    result = assocBlock(f).(Trait).getName().getText() + "." + name
    or
    not exists(assocBlock(f)) and result = name
  )
}

string fid(Function f) { result = grp(f) + "." + label(f) }

/** The library's location of a function starts at its doc comment and attributes. */
query predicate functions(string id, string g, string l, string file, int startLine, int endLine) {
  exists(Function f |
    listed(f) and
    id = fid(f) and
    g = grp(f) and
    l = label(f) and
    file = f.getFile().getRelativePath() and
    startLine = f.getLocation().getStartLine() and
    endLine = f.getLocation().getEndLine()
  )
}

/**
 * What a call to `target` is drawn as: the listed function that contains
 * it, or for a generated trait implementation such as `#[derive(Clone)]`,
 * which has no source to show, the trait's method.
 */
Function callee(Function target) {
  not named(target) and result = owner(target)
  or
  named(target) and
  if macroWritten(target) and exists(target.getFile().getRelativePath())
  then target.implements(result)
  else result = target
}

/** The name at a call site, which tells calls written there from those a macro generated. */
AstNode calleeName(Expr site) {
  result = site.(MethodCallExpr).getIdentifier() or
  result = site.(CallExpr).getFunction() or
  result = site.(PathExpr)
}

/**
 * Calls use the static target, so a call through a trait object or a generic
 * bound points at the trait's method. Functions passed by name
 * (`.map(Self::convert)`) are included as references.
 */
query predicate edges(
  string callerId, string calleeId, string calleeGrp, string calleeLabel, string file, int line
) {
  exists(Expr site, Function target, Function callee |
    (
      target = site.(Call).getStaticTarget() and
      (site instanceof CallExpr or site instanceof MethodCallExpr)
      or
      // `Foo::from` names every `From` impl of `Foo` until a call's types pick one.
      target = unique(Function t | t = resolvePath(site.(PathExpr).getPath())) and
      not site = any(CallExpr c).getFunction()
    ) and
    not generated(calleeName(site)) and
    callee = callee(target) and
    listed(owner(site)) and
    callerId = fid(owner(site)) and
    calleeId = fid(callee) and
    calleeGrp = grp(callee) and
    calleeLabel = label(callee) and
    file = site.getFile().getRelativePath() and
    line = site.getLocation().getStartLine()
  )
}

/** Every extracted source file, so the driver can detect partial extraction. */
query predicate files(string path) { path = any(SourceFile f).getFile().getRelativePath() }

/** `pub` without a restriction such as `pub(crate)`. */
predicate isPub(Item i) {
  exists(Visibility v |
    v =
      [
        i.(Function).getVisibility(), i.(Module).getVisibility(), i.(Struct).getVisibility(),
        i.(Enum).getVisibility(), i.(Union).getVisibility(), i.(Trait).getVisibility(),
        i.(TypeAlias).getVisibility(), i.(Use).getVisibility()
      ] and
    not v.hasVisibilityInner()
  )
}

/** Library crates, whose root is a `lib.rs`. Binaries, tests and examples have no API. */
predicate libraryCrate(Crate c) {
  c.getLocation().getFile().getBaseName() = "lib.rs" and
  exists(c.getLocation().getFile().getRelativePath())
}

/** The item list, file or crate root that holds the items of module or crate `m`. */
AstNode body(ItemNode m) {
  result = m.(Module).getItemList() or
  fileImport(m, result) or
  result = m.(Crate).getSourceFile()
}

/**
 * Items other crates can name: those declared `pub` in a reachable module,
 * starting from a library crate's root, and those it re-exports with `pub use`.
 */
ItemNode exposed() {
  libraryCrate(result)
  or
  exists(ItemNode m | m = exposed() and (m instanceof Crate or m instanceof Module) |
    result = m.getASuccessor(_) and
    result.getImmediateParent() = [m, body(m).(ItemNode)] and
    isPub(result)
    or
    exists(Use u, UseTree t |
      u.getParentNode() = body(m) and
      isPub(u) and
      t.getParentNode*() = u and
      result = resolvePath(t.getPath())
    )
  )
}

/** A trait or type from outside the repository, or one other crates can name. */
predicate nameable(ItemNode t) { t = exposed() or not exists(t.getFile().getRelativePath()) }

/**
 * Functions other crates can call: exposed functions, `pub` methods of
 * exposed types (and of `dyn Trait` for an exposed trait), methods of exposed
 * traits, and implementations of nameable traits for exposed types, or for
 * every type (`impl<T: Bound> Trait for T`).
 */
query predicate public(string id) {
  exists(Function f | listed(f) and id = fid(f) |
    f = exposed()
    or
    exists(ImplItemNode i | i = assocBlock(f) |
      not i.(Impl).hasTraitTy() and
      isPub(f) and
      (
        i.resolveSelfTy() = exposed()
        or
        resolvePath(i.(Impl)
              .getSelfTy()
              .(DynTraitTypeRepr)
              .getTypeBoundList()
              .getABound()
              .getTypeRepr()
              .(PathTypeRepr)
              .getPath()) = exposed()
      )
      or
      nameable(i.resolveTraitTy()) and
      (i.resolveSelfTy() = exposed() or i.isBlanketImplementation())
    )
    or
    assocBlock(f) = exposed()
  )
}

/** `implId` implements the trait method `superId`, so a call to the trait method may run it. */
query predicate overrides(string implId, string superId, string superGrp, string superLabel) {
  exists(Function impl, Function sup |
    listed(impl) and
    impl.implements(sup) and
    implId = fid(impl) and
    superId = fid(sup) and
    superGrp = grp(sup) and
    superLabel = label(sup)
  )
}

/** A module whose name says it holds tests: `tests`, `test_helpers`, `core_tests`. */
predicate testModule(Module m) { m.getName().getText().regexpMatch("tests?|test_.*|.*_tests?") }

predicate inTestModule(Item i) {
  testModule(declaringModule(i))
  or
  inTestModule(declaringModule(i))
}

/**
 * Test functions in ordinary source files: `#[test]`, `#[tokio::test]` and
 * `#[rstest]` functions, and everything in a test module. The extractor does
 * not keep the text of `cfg` predicates, so `#[cfg(test)]` itself cannot be read.
 */
query predicate tests(string id) {
  exists(Function f | listed(f) and id = fid(f) |
    exists(Function g | g = f or rewrite(f, g) |
      g.getAnAttr().(Attr).getMeta().getMetaPath().getText() = ["test", "rstest"]
    )
    or
    inTestModule(f)
  )
}
