using System.Text;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace Proteus.CSharpObfuscator;

/// <summary>
/// Mono.Cecil based backend for compiled .NET assemblies.
///
/// Only metadata names are changed: private fields, private ordinary methods,
/// and private parameters.  IL instructions keep pointing at the same
/// <c>MethodDefinition</c>/<c>FieldDefinition</c> instances, so call sites,
/// virtual slots, and member references are updated by Cecil without touching
/// instruction offsets.
///
/// The backend deliberately refuses inputs whose correctness cannot be
/// guaranteed: strong-named assemblies (the signature would no longer match),
/// mixed-mode assemblies (native code), serializable types (BinaryFormatter
/// stores field names), and types that consume reflection/interop attributes.
/// </summary>
internal static partial class Program
{
    private static bool IsAssemblyPath(string filename) =>
        filename.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)
        || filename.EndsWith(".exe", StringComparison.OrdinalIgnoreCase);

    private static object TransformAssembly(Request request)
    {
        byte[] input;
        try
        {
            input = Convert.FromBase64String(request.Code);
        }
        catch (FormatException error)
        {
            throw new InvalidOperationException(
                "assembly request code is not valid base64: " + error.Message
            );
        }

        if (input.Length < 2 || input[0] != (byte)'M' || input[1] != (byte)'Z')
        {
            throw new InvalidOperationException(
                "input is not a managed PE file (missing MZ header)"
            );
        }

        var options = ParseOptions(request.Options);
        var warnings = new List<string>();
        var names = new List<NameRecord>();
        var existing = new HashSet<string>(StringComparer.Ordinal);

        using var inputStream = new MemoryStream(input, writable: false);
        using var module = ModuleDefinition.ReadModule(
            inputStream,
            new ReaderParameters
            {
                InMemory = true,
                ReadSymbols = false,
                ReadingMode = ReadingMode.Immediate,
            }
        );

        if (module.Assembly?.Name.PublicKey is { Length: > 0 })
        {
            throw new InvalidOperationException(
                "strong-named assemblies are not supported: renaming would "
                + "invalidate the assembly signature"
            );
        }

        if ((module.Attributes & ModuleAttributes.ILOnly) == 0)
        {
            throw new InvalidOperationException(
                "mixed-mode assemblies are not supported: only IL-only assemblies "
                + "can be renamed safely"
            );
        }

        var types = FlattenTypes(module.Types);
        foreach (var type in types)
        {
            existing.Add(type.Name);
        }
        foreach (var type in types)
        {
            foreach (var field in type.Fields)
            {
                existing.Add(field.Name);
            }
            foreach (var method in type.Methods)
            {
                existing.Add(method.Name);
                foreach (var parameter in method.Parameters)
                {
                    if (!string.IsNullOrEmpty(parameter.Name))
                    {
                        existing.Add(parameter.Name);
                    }
                }
            }
        }

        if (options.Locals)
        {
            warnings.Add(
                "assembly input: local variable debug names are not rewritten "
                + "without a portable PDB"
            );
        }

        var counter = 0;
        var entryPoint = module.EntryPoint;
        foreach (var type in types)
        {
            if (!IsRenamableType(type))
            {
                continue;
            }

            foreach (var field in type.Fields)
            {
                if (!options.Members || !IsRenamableField(field))
                {
                    continue;
                }

                var generated = AllocateName(
                    request.Seed,
                    request.Filename,
                    field.Name,
                    counter++,
                    existing
                );
                names.Add(
                    new NameRecord(type.FullName, field.Name, generated, "field")
                );
                field.Name = generated;
            }

            foreach (var method in type.Methods)
            {
                if (!IsRenamableMethod(method, entryPoint))
                {
                    continue;
                }

                if (options.Members)
                {
                    var generated = AllocateName(
                        request.Seed,
                        request.Filename,
                        method.Name,
                        counter++,
                        existing
                    );
                    names.Add(
                        new NameRecord(type.FullName, method.Name, generated, "method")
                    );
                    method.Name = generated;
                }

                if (!options.Parameters)
                {
                    continue;
                }

                foreach (var parameter in method.Parameters)
                {
                    if (!IsRenamableParameter(parameter))
                    {
                        continue;
                    }

                    var generated = AllocateName(
                        request.Seed,
                        request.Filename,
                        parameter.Name,
                        counter++,
                        existing
                    );
                    names.Add(
                        new NameRecord(
                            type.FullName,
                            parameter.Name,
                            generated,
                            "parameter"
                        )
                    );
                    parameter.Name = generated;
                }
            }
        }

        using var output = new MemoryStream();
        module.Write(output, new WriterParameters { WriteSymbols = false });
        return new
        {
            ok = true,
            code = Convert.ToBase64String(output.ToArray()),
            names = names
                .OrderBy(info => info.Scope, StringComparer.Ordinal)
                .ThenBy(info => info.Original, StringComparer.Ordinal)
                .ThenBy(info => info.Kind, StringComparer.Ordinal)
                .ToList(),
            warnings,
        };
    }

    private static List<TypeDefinition> FlattenTypes(IEnumerable<TypeDefinition> roots)
    {
        var result = new List<TypeDefinition>();
        var pending = new Stack<TypeDefinition>(roots.Reverse());
        while (pending.Count > 0)
        {
            var type = pending.Pop();
            result.Add(type);
            for (var index = type.NestedTypes.Count - 1; index >= 0; index--)
            {
                pending.Push(type.NestedTypes[index]);
            }
        }

        return result;
    }

    private static bool IsRenamableType(TypeDefinition type)
    {
        if (type.Name == "<Module>" || type.Name.StartsWith("<", StringComparison.Ordinal))
        {
            return false;
        }

        if (type.IsEnum || type.IsInterface)
        {
            return false;
        }

        if (HasAttribute(type, "System.Runtime.CompilerServices.CompilerGeneratedAttribute"))
        {
            return false;
        }

        // BinaryFormatter and ISerializable persist member names.
        if (
            (type.Attributes & TypeAttributes.Serializable) != 0
            || type.Interfaces.Any(implementation =>
                implementation.InterfaceType.FullName
                == "System.Runtime.Serialization.ISerializable"
            )
        )
        {
            return false;
        }

        // Delegates have runtime-defined Invoke/BeginInvoke names.
        var baseName = type.BaseType?.FullName;
        if (baseName is "System.MulticastDelegate" or "System.Delegate")
        {
            return false;
        }

        return true;
    }

    private static bool IsRenamableField(FieldDefinition field)
    {
        if ((field.Attributes & FieldAttributes.Literal) != 0)
        {
            return false;
        }

        if ((field.Attributes & FieldAttributes.SpecialName) != 0)
        {
            return false;
        }

        if (
            field.Name.StartsWith("<", StringComparison.Ordinal)
            || field.HasCustomAttributes
            || field.HasConstant
        )
        {
            return false;
        }

        return true;
    }

    private static bool IsRenamableMethod(
        MethodDefinition method,
        MethodDefinition? entryPoint
    )
    {
        if (method == entryPoint)
        {
            return false;
        }

        if (method.IsConstructor || method.Name == "Main")
        {
            return false;
        }

        if (
            (method.Attributes
                & (
                    MethodAttributes.SpecialName
                    | MethodAttributes.RTSpecialName
                    | MethodAttributes.Virtual
                    | MethodAttributes.Abstract
                )) != 0
        )
        {
            return false;
        }

        if (
            method.IsPInvokeImpl
            || (method.ImplAttributes & MethodImplAttributes.CodeTypeMask)
                != MethodImplAttributes.IL
        )
        {
            return false;
        }

        if (
            method.Name.StartsWith("<", StringComparison.Ordinal)
            || method.HasCustomAttributes
            || method.Overrides.Count > 0
        )
        {
            return false;
        }

        // Only private members are safe in a closed-world assembly: public and
        // internal members can be referenced from other assemblies by name.
        return method.IsPrivate;
    }

    private static bool IsRenamableParameter(ParameterDefinition parameter) =>
        !string.IsNullOrEmpty(parameter.Name)
        && !parameter.Name.StartsWith("<", StringComparison.Ordinal);

    private static bool HasAttribute(ICustomAttributeProvider provider, string fullName) =>
        provider.HasCustomAttributes
        && provider.CustomAttributes.Any(attribute =>
            attribute.AttributeType.FullName == fullName
        );
}
