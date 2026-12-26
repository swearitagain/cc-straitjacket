using System;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text;
using SoulsFormats;

// Compare normalized, packed FLVER vertices, including every LOD and the motion blur passes.
class VerifyLayer
{
    static void Check(bool ok, string reason)
    {
        if (!ok) throw new InvalidDataException(reason);
    }

    static void Compare(FLVER.Vertex a, FLVER.Vertex b, bool layer)
    {
        Check(a.Normal == b.Normal && a.NormalW == b.NormalW, "Normal changed, layer=" + layer);
        Check(a.Tangents.SequenceEqual(b.Tangents), "Tangent changed, layer=" + layer);
        Check(a.Colors.SequenceEqual(b.Colors), "Color changed, layer=" + layer);
        Check(a.UVs[0] == b.UVs[0], "UV0 changed");
        // The original toon shader packs the outline normal in UV1. The glow shader has no outline.
        if (!layer)
            Check(a.Position == b.Position && a.UVs.SequenceEqual(b.UVs), "Base vertex changed");
        for (int k = 0; k < 4; k++)
            Check(a.BoneIndices[k] == b.BoneIndices[k] && a.BoneWeights[k] == b.BoneWeights[k],
                "Skin weights changed");
    }

    static void Main(string[] args)
    {
        try { Run(args); }
        catch (Exception e) {
            Console.Error.WriteLine(e.GetType().Name);
            Console.Error.WriteLine(e.Message);
            Console.Error.WriteLine(e.StackTrace);
            Environment.ExitCode = 1;
        }
    }

    static void Run(string[] args)
    {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        if (args.Length != 5) throw new ArgumentException("baseHD baseBD baseAM newBD newAM");
        var head = FLVER2.Read(args[0]);
        var body = FLVER2.Read(args[1]);
        var arms = FLVER2.Read(args[2]);
        var full = FLVER2.Read(args[3]);
        var light = FLVER2.Read(args[4]);
        var original = body.Meshes.Concat(arms.Meshes).ToArray();
        Check(original.Length == full.Meshes.Count, "Missing base mesh");
        int vertices = 0, faces = 0;
        for (int i = 0; i < original.Length; i++)
        {
            var a = original[i];
            var b = full.Meshes[i];
            var src = i < body.Meshes.Count ? body : arms;
            Check(a.MaterialIndex == b.MaterialIndex &&
                src.Materials[a.MaterialIndex].MTD == full.Materials[b.MaterialIndex].MTD, "Material changed");
            Check(a.Vertices.Count == b.Vertices.Count && a.NodeIndex == b.NodeIndex, "Mesh layout changed");
            for (int v = 0; v < a.Vertices.Count; v++) Compare(a.Vertices[v], b.Vertices[v], false);
            vertices += a.Vertices.Count;
            Check(a.FaceSets.Count == 6 && a.FaceSets.Count == b.FaceSets.Count, "Missing LOD");
            for (int l = 0; l < a.FaceSets.Count; l++)
            {
                var f = a.FaceSets[l];
                var g = b.FaceSets[l];
                Check(f.Flags == g.Flags && f.CullBackfaces == g.CullBackfaces &&
                    f.Indices.SequenceEqual(g.Indices), "Face set changed");
            }
            faces += a.FaceSets[0].Indices.Count / 3;
        }
        Check(light.Meshes.Count == 2 && light.Materials.Count == 1, "Unexpected light mesh");
        for (int i = 0; i < 2; i++)
        {
            var src = i == 0 ? head : body;
            var gem = src.Meshes.Single(m => src.Materials[m.MaterialIndex].Name == "CCS3_Ornament");
            var layer = light.Meshes[i];
            var originalIndices = gem.FaceSets[0].Indices.Where(index =>
                gem.Vertices[index].UVs[0].X >= 0.5f && gem.Vertices[index].UVs[0].X < 0.75f).ToArray();
            Check(layer.MaterialIndex == 0 && layer.FaceSets.Count == 6 &&
                originalIndices.Length == (i == 0 ? 60 : 76) * 3, "Unexpected inlay layout");
            var source = originalIndices.Distinct().OrderBy(k => k).ToArray();
            Check(source.Length == layer.Vertices.Count, "Inlay vertex count changed");
            Vector3 offset = layer.Vertices[0].Position - gem.Vertices[source[0]].Position;
            for (int j = 0; j < source.Length; j++)
            {
                var a = gem.Vertices[source[j]];
                var b = layer.Vertices[j];
                Compare(a, b, true);
                Check(Vector3.Distance(b.Position - a.Position, offset) < 0.000001f,
                    "Inconsistent inlay offset");
            }
            // The PBR writer can reverse the whole mesh relative to the two-sided toon source.
            // Accept one consistent winding, never an arbitrary permutation per triangle or LOD.
            bool reversed = source[layer.FaceSets[0].Indices[1]] != originalIndices[1];
            foreach (var f in layer.FaceSets)
            {
                Check(!f.CullBackfaces && originalIndices.Length == f.Indices.Count, "Invalid layer face set");
                for (int j = 0; j < originalIndices.Length; j++)
                {
                    int k = !reversed || j % 3 == 0 ? j : j + (j % 3 == 1 ? 1 : -1);
                    Check(source[f.Indices[k]] == originalIndices[j], "Layer topology changed");
                }
            }
            Check(offset.Length() > 0.0002f && offset.Length() < 0.0004f, "Invalid inlay clearance");
        }
        Console.WriteLine("Base vertices={0} faces={1}, inlays=136, all six face sets checked", vertices, faces);
    }
}
