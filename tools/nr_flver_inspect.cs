using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text;
using SoulsFormats;

class Program
{
    static void Main(string[] args)
    {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        CultureInfo.DefaultThreadCurrentCulture = CultureInfo.InvariantCulture;
        if (args.Length < 1)
        {
            Console.WriteLine("Usage: nr_flver_inspect <path.flver> [--bones-json out.json]");
            return;
        }
        var flver = FLVER2.Read(args[0]);
        Console.WriteLine("FILE: " + args[0]);
        Console.WriteLine(string.Format("Header: Ver=0x{0:X} BigEndian={1} Unicode={2} Unk4A={3} Unk4C={4} Unk5C={5} Unk5D={6} Unk68={7}",
            flver.Header.Version, flver.Header.BigEndian, flver.Header.Unicode, flver.Header.Unk4A, flver.Header.Unk4C, flver.Header.Unk5C, flver.Header.Unk5D, flver.Header.Unk68));
        Console.WriteLine(string.Format("BBox: Min=({0},{1},{2}) Max=({3},{4},{5})",
            flver.Header.BoundingBoxMin.X, flver.Header.BoundingBoxMin.Y, flver.Header.BoundingBoxMin.Z,
            flver.Header.BoundingBoxMax.X, flver.Header.BoundingBoxMax.Y, flver.Header.BoundingBoxMax.Z));
        Console.WriteLine(string.Format("Counts: Nodes={0} Dummies={1} Materials={2} GXLists={3} BufferLayouts={4} Meshes={5}",
            flver.Nodes.Count, flver.Dummies.Count, flver.Materials.Count, flver.GXLists.Count, flver.BufferLayouts.Count, flver.Meshes.Count));

        Console.WriteLine("--- Materials ---");
        for (int i = 0; i < flver.Materials.Count; i++)
        {
            var m = flver.Materials[i];
            Console.WriteLine(string.Format("  [{0}] Name={1} | MTD={2} | GXIndex={3}",
                i, m.Name, m.MTD, m.GXIndex));
            foreach (var t in m.Textures)
                Console.WriteLine(string.Format("      Tex Type={0} Path={1} Scale=({2},{3}) U10={4} U11={5}",
                    t.Type, t.Path, t.Scale.X, t.Scale.Y, t.Unk10, t.Unk11));
        }

        Console.WriteLine("--- GXLists ---");
        for (int i = 0; i < flver.GXLists.Count; i++)
        {
            var gx = flver.GXLists[i];
            var items = string.Join(", ", gx.Select(x => string.Format("{0}(u4={1},len={2},hex={3})", x.ID, x.Unk04, x.Data.Length, BitConverter.ToString(x.Data).Replace("-", ""))));
            Console.WriteLine(string.Format("  [{0}] {1}", i, items));
        }

        Console.WriteLine("--- BufferLayouts ---");
        for (int i = 0; i < flver.BufferLayouts.Count; i++)
        {
            var bl = flver.BufferLayouts[i];
            var mems = string.Join(", ", bl.Select(x => string.Format("{0}[{1}]:{2}", x.Semantic, x.Index, x.Type)));
            Console.WriteLine(string.Format("  [{0}] {1}", i, mems));
        }

        Console.WriteLine("--- Meshes ---");
        for (int i = 0; i < flver.Meshes.Count; i++)
        {
            var me = flver.Meshes[i];
            var fs = string.Join(", ", me.FaceSets.Select(f => string.Format("flags={0}/cull={1}/strip={2}/idx={3}", f.Flags, f.CullBackfaces, f.TriangleStrip, f.Indices.Count)));
            var vb = string.Join("+", me.VertexBuffers.Select(v => v.LayoutIndex.ToString()));
            Console.WriteLine(string.Format("  [{0}] Mat={1} Node={2} Dyn={3} Verts={4} BBox={5} VBufs={6} Bones={7} FS=[{8}]",
                i, me.MaterialIndex, me.NodeIndex, me.Dynamic, me.Vertices.Count, me.BoundingBox != null, vb, me.BoneIndices.Count, fs));
        }

        Console.WriteLine("--- Dummies (first 6) ---");
        for (int i = 0; i < Math.Min(6, flver.Dummies.Count); i++)
        {
            var d = flver.Dummies[i];
            Console.WriteLine(string.Format("  [{0}] RefID={1} Pos=({2:F3},{3:F3},{4:F3}) Par={5} Att={6} Flag1={7}",
                i, d.ReferenceID, d.Position.X, d.Position.Y, d.Position.Z, d.ParentBoneIndex, d.AttachBoneIndex, d.Flag1));
        }

        Console.WriteLine("--- Nodes (first 10) ---");
        for (int i = 0; i < Math.Min(10, flver.Nodes.Count); i++)
        {
            var n = flver.Nodes[i];
            Console.WriteLine(string.Format("  [{0}] {1} par={2} fc={3} ns={4} ps={5} flg={6} T=({7:F6},{8:F6},{9:F6}) R=({10:F6},{11:F6},{12:F6}) S=({13:F6},{14:F6},{15:F6})",
                i, n.Name, n.ParentIndex, n.FirstChildIndex, n.NextSiblingIndex, n.PreviousSiblingIndex, n.Flags,
                n.Translation.X, n.Translation.Y, n.Translation.Z, n.Rotation.X, n.Rotation.Y, n.Rotation.Z, n.Scale.X, n.Scale.Y, n.Scale.Z));
        }

        if (args.Length >= 3 && args[1] == "--bones-json")
        {
            using (var sw = new StreamWriter(args[2], false, Encoding.UTF8))
            {
                sw.WriteLine("[");
                for (int i = 0; i < flver.Nodes.Count; i++)
                {
                    var n = flver.Nodes[i];
                    var nameEsc = n.Name.Replace("\\", "\\\\").Replace("\"", "\\\"");
                    var comma = (i + 1 < flver.Nodes.Count) ? "," : "";
                    sw.WriteLine(string.Format(CultureInfo.InvariantCulture,
                        "  {{\"name\":\"{0}\",\"parent\":{1},\"flags\":{2},\"translation\":[{3:R},{4:R},{5:R}],\"rotation_euler\":[{6:R},{7:R},{8:R}],\"scale\":[{9:R},{10:R},{11:R}]}}{12}",
                        nameEsc, n.ParentIndex, (int)n.Flags,
                        n.Translation.X, n.Translation.Y, n.Translation.Z,
                        n.Rotation.X, n.Rotation.Y, n.Rotation.Z,
                        n.Scale.X, n.Scale.Y, n.Scale.Z, comma));
                }
                sw.WriteLine("]");
            }
            Console.WriteLine("Wrote bones JSON: " + args[2]);
        }
    }
}
