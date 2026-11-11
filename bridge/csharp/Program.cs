using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

namespace Proteus.CSharpObfuscator;

internal sealed record Request(
    string Code,
    string Filename,
    string Seed,
    JsonElement Options
);

internal sealed record RenameInfo(
    string Generated,
    string Kind,
    string Scope,
    string Original,
    int Position
);

internal sealed record NameRecord(
    string Scope,
    string Original,
    string Generated,
    string Kind
);

internal static partial class Program
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    private static readonly Lazy<IReadOnlyList<MetadataReference>> References = new(
        () =>
        {
            var tpa = (string?)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") ?? string.Empty;
            return tpa.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
                .Where(File.Exists)
                .Select(path => (MetadataReference)MetadataReference.CreateFromFile(path))
                .ToList();
        }
    );

    private static int Main(string[] args)
    {
        if (args.Contains("--self-test"))
        {
            SelfTest();
            return 0;
        }

        if (args.Contains("--server"))
        {
            Serve();
            return 0;
        }

        var raw = Console.In.ReadToEnd();
        Console.Out.WriteLine(Process(raw));
        return 0;
    }

    private static void Serve()
    {
        string? line;
        while ((line = Console.In.ReadLine()) != null)
        {
            if (string.IsNullOrWhiteSpace(line))
            {
                continue;
            }

            Console.Out.WriteLine(Process(line));
            Console.Out.Flush();
        }
    }

    private static string Process(string raw)
    {
        try
        {
            return JsonSerializer.Serialize(Transform(raw), JsonOptions);
        }
        catch (Exception error)
        {
            return JsonSerializer.Serialize(
                new
                {
                    ok = false,
                    error = error.Message,
                    stack = error.StackTrace,
                },
                JsonOptions
            );
        }
    }

    private static object Transform(string raw)
    {
        var request =
            JsonSerializer.Deserialize<Request>(raw, JsonOptions)
            ?? throw new InvalidOperationException("empty request");
        if (string.IsNullOrWhiteSpace(request.Code))
        {
            throw new InvalidOperationException("request.code is empty");
        }

        if (IsAssemblyPath(request.Filename))
        {
            return TransformAssembly(request);
        }

        var options = ParseOptions(request.Options);
        var parseOptions = new CSharpParseOptions(
            LanguageVersion.Latest,
            DocumentationMode.None,
            SourceCodeKind.Regular
        );
        var tree = CSharpSyntaxTree.ParseText(
            request.Code,
            parseOptions,
            request.Filename,
            Encoding.UTF8
        );
        var root = tree.GetRoot();
        var compilation = CSharpCompilation.Create(
            "Proteus.File",
            new[] { tree },
            References.Value,
            new CSharpCompilationOptions(
                OutputKind.DynamicallyLinkedLibrary,
                allowUnsafe: true,
                nullableContextOptions: NullableContextOptions.Enable
            )
        );
        var model = compilation.GetSemanticModel(tree, ignoreAccessibility: true);

        var existing = new HashSet<string>(
            root.DescendantTokens()
                .Where(token => token.IsKind(SyntaxKind.IdentifierToken))
                .Select(token => token.ValueText)
        );
        var map = BuildRenameMap(
            root,
            model,
            request.Seed,
            request.Filename,
            options,
            existing
        );
        if (map.Count == 0)
        {
            return new
            {
                ok = true,
                code = request.Code,
                names = Array.Empty<NameRecord>(),
                warnings = new[] { "no local identifiers were eligible for renaming" },
            };
        }

        var rewriter = new RenameRewriter(model, map);
        var newRoot = (CompilationUnitSyntax)rewriter.Visit(root)!;
        var newCode = newRoot.ToFullString();
        if (request.Code.EndsWith('\n') && !newCode.EndsWith('\n'))
        {
            newCode += "\n";
        }

        var checkTree = CSharpSyntaxTree.ParseText(
            newCode,
            parseOptions,
            request.Filename
        );
        var errors = checkTree
            .GetDiagnostics()
            .Where(diagnostic => diagnostic.Severity == DiagnosticSeverity.Error)
            .Take(5)
            .Select(diagnostic => diagnostic.ToString())
            .ToList();
        if (errors.Count > 0)
        {
            throw new InvalidOperationException(
                "generated C# has syntax errors: " + string.Join("; ", errors)
            );
        }

        var names = map.Values
            .OrderBy(info => info.Scope, StringComparer.Ordinal)
            .ThenBy(info => info.Original, StringComparer.Ordinal)
            .Select(info => new NameRecord(
                info.Scope,
                info.Original,
                info.Generated,
                info.Kind
            ))
            .ToList();
        return new
        {
            ok = true,
            code = newCode,
            names,
            warnings = Array.Empty<string>(),
        };
    }

    private sealed record Options(
        bool Locals,
        bool Parameters,
        bool Members,
        HashSet<string> Preserve
    );

    private static Options ParseOptions(JsonElement element)
    {
        if (element.ValueKind != JsonValueKind.Object)
        {
            return new Options(
                Locals: true,
                Parameters: true,
                Members: false,
                Preserve: new HashSet<string>(StringComparer.Ordinal)
            );
        }

        return new Options(
            Locals: ReadBool(element, "locals", true),
            Parameters: ReadBool(element, "parameters", true),
            Members: ReadBool(element, "members", false),
            Preserve: ReadStrings(element, "preserve")
        );
    }

    private static HashSet<string> ReadStrings(JsonElement element, string name)
    {
        var values = new HashSet<string>(StringComparer.Ordinal);
        foreach (var property in element.EnumerateObject())
        {
            if (
                !string.Equals(property.Name, name, StringComparison.OrdinalIgnoreCase)
                || property.Value.ValueKind != JsonValueKind.Array
            )
            {
                continue;
            }

            foreach (var item in property.Value.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.String && item.GetString() is { } text)
                {
                    values.Add(text);
                }
            }
        }

        return values;
    }

    private static bool ReadBool(JsonElement element, string name, bool fallback)
    {
        foreach (var property in element.EnumerateObject())
        {
            if (!string.Equals(property.Name, name, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            return property.Value.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                _ => fallback,
            };
        }

        return fallback;
    }

    private static Dictionary<ISymbol, RenameInfo> BuildRenameMap(
        SyntaxNode root,
        SemanticModel model,
        string seed,
        string filename,
        Options options,
        HashSet<string> existing
    )
    {
        var map = new Dictionary<ISymbol, RenameInfo>(SymbolEqualityComparer.Default);
        foreach (var node in root.DescendantNodes())
        {
            ISymbol? symbol = node switch
            {
                VariableDeclaratorSyntax variable => model.GetDeclaredSymbol(variable),
                ParameterSyntax parameter => model.GetDeclaredSymbol(parameter),
                ForEachStatementSyntax statement => model.GetDeclaredSymbol(statement),
                CatchDeclarationSyntax declaration => model.GetDeclaredSymbol(declaration),
                SingleVariableDesignationSyntax designation =>
                    model.GetDeclaredSymbol(designation),
                FromClauseSyntax clause => model.GetDeclaredSymbol(clause),
                LetClauseSyntax clause => model.GetDeclaredSymbol(clause),
                JoinClauseSyntax clause => model.GetDeclaredSymbol(clause),
                QueryContinuationSyntax continuation =>
                    model.GetDeclaredSymbol(continuation),
                LocalFunctionStatementSyntax function =>
                    model.GetDeclaredSymbol(function),
                MethodDeclarationSyntax method when options.Members =>
                    model.GetDeclaredSymbol(method),
                _ => null,
            };
            if (symbol is null || map.ContainsKey(symbol))
            {
                continue;
            }

            if (!ShouldRename(symbol, options))
            {
                continue;
            }

            var location = symbol.Locations.FirstOrDefault(location => location.IsInSource);
            if (location is null)
            {
                continue;
            }

            var kind = KindOf(symbol);
            var generated = AllocateName(
                seed,
                filename,
                symbol.Name,
                location.SourceSpan.Start,
                existing
            );
            var scope =
                symbol.ContainingSymbol?.ToDisplayString(
                    SymbolDisplayFormat.CSharpErrorMessageFormat
                ) ?? filename;
            map[symbol] = new RenameInfo(
                generated,
                kind,
                scope,
                symbol.Name,
                location.SourceSpan.Start
            );
        }

        return map;
    }

    private static bool ShouldRename(ISymbol symbol, Options options)
    {
        if (symbol.IsImplicitlyDeclared || string.IsNullOrEmpty(symbol.Name))
        {
            return false;
        }

        if (symbol.Name is "_" or "this" or "base" or "value")
        {
            return false;
        }

        if (options.Preserve.Contains(symbol.Name))
        {
            return false;
        }

        if (symbol.Name.StartsWith("<", StringComparison.Ordinal))
        {
            return false;
        }

        if (symbol is IParameterSymbol parameter)
        {
            if (!options.Parameters || parameter.IsThis)
            {
                return false;
            }

            return IsInternalMember(parameter.ContainingSymbol);
        }

        if (symbol is ILocalSymbol)
        {
            return options.Locals;
        }

        if (symbol is IRangeVariableSymbol)
        {
            return options.Locals;
        }

        if (symbol is IMethodSymbol method && method.MethodKind == MethodKind.LocalFunction)
        {
            return options.Locals;
        }

        if (symbol is IMethodSymbol memberMethod && options.Members)
        {
            if (memberMethod.MethodKind is not (
                MethodKind.Ordinary or MethodKind.ExplicitInterfaceImplementation
            ))
            {
                return false;
            }

            // The CLR entry point is looked up by name; renaming it produces an
            // assembly that no longer runs (CS5001).
            if (memberMethod.IsStatic && memberMethod.Name == "Main")
            {
                return false;
            }

            return memberMethod.DeclaredAccessibility == Accessibility.Private
                && !IsInPartialType(memberMethod);
        }

        if (symbol is IFieldSymbol field && options.Members)
        {
            return field.DeclaredAccessibility == Accessibility.Private
                && !field.IsConst
                && !IsInPartialType(field);
        }

        return false;
    }

    private static bool IsInternalMember(ISymbol? containing)
    {
        if (containing is not IMethodSymbol method)
        {
            return false;
        }

        if (method.MethodKind == MethodKind.LocalFunction)
        {
            return true;
        }

        if (method.MethodKind == MethodKind.AnonymousFunction)
        {
            return true;
        }

        if (method.DeclaredAccessibility is Accessibility.Public
            or Accessibility.Protected
            or Accessibility.ProtectedOrInternal
            or Accessibility.ProtectedAndInternal
            or Accessibility.Internal)
        {
            return false;
        }

        if (method.ContainingType?.IsRecord == true)
        {
            return false;
        }

        return method.DeclaredAccessibility == Accessibility.Private
            && !IsInPartialType(method);
    }

    private static bool IsInPartialType(ISymbol symbol)
    {
        for (var type = symbol.ContainingType; type is not null; type = type.ContainingType)
        {
            if (type.DeclaringSyntaxReferences.Any(reference =>
                reference.GetSyntax() is TypeDeclarationSyntax declaration
                && declaration.Modifiers.Any(SyntaxKind.PartialKeyword)))
            {
                return true;
            }
        }

        return false;
    }

    private static string KindOf(ISymbol symbol) =>
        symbol switch
        {
            IParameterSymbol => "parameter",
            ILocalSymbol local when local.IsConst => "const",
            ILocalSymbol => "local",
            IRangeVariableSymbol => "query",
            IMethodSymbol method when method.MethodKind == MethodKind.LocalFunction =>
                "local_function",
            IMethodSymbol => "method",
            IFieldSymbol => "field",
            _ => symbol.Kind.ToString().ToLowerInvariant(),
        };

    private static string AllocateName(
        string seed,
        string filename,
        string original,
        int position,
        HashSet<string> existing
    )
    {
        for (var counter = 0; counter < 10_000; counter++)
        {
            using var hmac = new HMACSHA256(Encoding.UTF8.GetBytes(seed));
            var material = Encoding.UTF8.GetBytes(
                $"{filename}\u001f{original}\u001f{position}\u001f{counter}"
            );
            var digest = hmac.ComputeHash(material);
            var candidate =
                "_0x" + Convert.ToHexString(digest.AsSpan(0, 8)).ToLowerInvariant();
            if (
                !existing.Contains(candidate)
                && SyntaxFacts.GetKeywordKind(candidate) == SyntaxKind.None
                && SyntaxFacts.GetContextualKeywordKind(candidate) == SyntaxKind.None
            )
            {
                existing.Add(candidate);
                return candidate;
            }
        }

        throw new InvalidOperationException("unable to allocate a unique C# identifier");
    }

    private static void SelfTest()
    {
        const string code = """
            using System;

            class Sample
            {
                private static int Add(int left, int right)
                {
                    int total = left + right;
                    return total;
                }

                static void Main()
                {
                    Console.WriteLine(Add(2, 3));
                }
            }
            """;
        var raw = JsonSerializer.Serialize(
            new
            {
                code,
                filename = "Sample.cs",
                seed = "self-test",
                options = new { locals = true, parameters = true, members = false },
            },
            JsonOptions
        );
        var response = JsonSerializer.Deserialize<JsonElement>(Process(raw));
        if (!response.GetProperty("ok").GetBoolean())
        {
            throw new InvalidOperationException(response.GetProperty("error").GetString());
        }

        var output = response.GetProperty("code").GetString() ?? string.Empty;
        if (!output.Contains("_0x", StringComparison.Ordinal))
        {
            throw new InvalidOperationException("self-test did not rename any identifiers");
        }

        Console.WriteLine("self-test ok");
        Console.WriteLine(output);
    }

    private sealed class RenameRewriter : CSharpSyntaxRewriter
    {
        private readonly SemanticModel _model;
        private readonly IReadOnlyDictionary<ISymbol, RenameInfo> _map;

        public RenameRewriter(
            SemanticModel model,
            IReadOnlyDictionary<ISymbol, RenameInfo> map
        )
        {
            _model = model;
            _map = map;
        }

        private static SyntaxToken Renamed(SyntaxToken token, string text) =>
            SyntaxFactory.Identifier(token.LeadingTrivia, text, token.TrailingTrivia);

        private SyntaxToken RenameDeclared(ISymbol? symbol, SyntaxToken token) =>
            symbol is not null && _map.TryGetValue(symbol, out var info)
                ? Renamed(token, info.Generated)
                : token;

        public override SyntaxNode? VisitInvocationExpression(
            InvocationExpressionSyntax node
        )
        {
            // ``nameof(x)`` is a constant folded to the *source* spelling.  A
            // renamed reference would silently change program output, so leave
            // the whole expression untouched.
            if (
                node.Expression is IdentifierNameSyntax identifier
                && identifier.Identifier.ValueText == "nameof"
            )
            {
                return node;
            }

            return base.VisitInvocationExpression(node);
        }

        public override SyntaxNode? VisitIdentifierName(IdentifierNameSyntax node)
        {
            var symbol = _model.GetSymbolInfo(node).Symbol;
            if (symbol is not null && _map.TryGetValue(symbol, out var info))
            {
                return node.WithIdentifier(Renamed(node.Identifier, info.Generated));
            }

            return base.VisitIdentifierName(node);
        }

        public override SyntaxNode? VisitGenericName(GenericNameSyntax node)
        {
            var symbol = _model.GetSymbolInfo(node).Symbol;
            var visited = (GenericNameSyntax)base.VisitGenericName(node)!;
            if (symbol is not null && _map.TryGetValue(symbol, out var info))
            {
                return visited.WithIdentifier(Renamed(visited.Identifier, info.Generated));
            }

            return visited;
        }

        public override SyntaxNode? VisitVariableDeclarator(VariableDeclaratorSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (VariableDeclaratorSyntax)base.VisitVariableDeclarator(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitParameter(ParameterSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (ParameterSyntax)base.VisitParameter(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitForEachStatement(ForEachStatementSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (ForEachStatementSyntax)base.VisitForEachStatement(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitCatchDeclaration(CatchDeclarationSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (CatchDeclarationSyntax)base.VisitCatchDeclaration(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitSingleVariableDesignation(
            SingleVariableDesignationSyntax node
        )
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited =
                (SingleVariableDesignationSyntax)base.VisitSingleVariableDesignation(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitFromClause(FromClauseSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (FromClauseSyntax)base.VisitFromClause(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitLetClause(LetClauseSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (LetClauseSyntax)base.VisitLetClause(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitJoinClause(JoinClauseSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (JoinClauseSyntax)base.VisitJoinClause(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitQueryContinuation(QueryContinuationSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited =
                (QueryContinuationSyntax)base.VisitQueryContinuation(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitLocalFunctionStatement(
            LocalFunctionStatementSyntax node
        )
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited =
                (LocalFunctionStatementSyntax)base.VisitLocalFunctionStatement(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitMethodDeclaration(MethodDeclarationSyntax node)
        {
            var symbol = _model.GetDeclaredSymbol(node);
            var visited = (MethodDeclarationSyntax)base.VisitMethodDeclaration(node)!;
            return visited.WithIdentifier(RenameDeclared(symbol, visited.Identifier));
        }

        public override SyntaxNode? VisitNameColon(NameColonSyntax node)
        {
            var symbol = _model.GetSymbolInfo(node.Name).Symbol;
            var visited = (NameColonSyntax)base.VisitNameColon(node)!;
            if (symbol is not null && _map.TryGetValue(symbol, out var info))
            {
                return visited.WithName(
                    (IdentifierNameSyntax)
                        visited.Name.WithIdentifier(Renamed(visited.Name.Identifier, info.Generated))
                );
            }

            return visited;
        }
    }
}
