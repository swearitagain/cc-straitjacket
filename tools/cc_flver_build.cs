using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Numerics;
using System.Text;
using System.Web.Script.Serialization;
using SoulsFormats;

// Builds a Nightreign FLVER2 (v0x20021) directly from an exported binary+JSON spec.
// Uses a verified same-version reference FLVER2 ONLY for structural defaults (Header flags, GX00 template, Dummies template).
// Every bone, vertex, index, material, texture, and bounding box comes strictly from the new character's exported data.
class Program
{
    static float ToF(object o) { return Convert.ToSingle(o, CultureInfo.InvariantCulture); }
    static int ToI(object o) { return Convert.ToInt32(o, CultureInfo.InvariantCulture); }
    static bool ToB(object o) { return Convert.ToBoolean(o, CultureInfo.InvariantCulture); }

    static void Main(string[] args)
    {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        CultureInfo.DefaultThreadCurrentCulture = CultureInfo.InvariantCulture;
        if (args.Length < 4)
        {
            Console.WriteLine("Usage: nr_flver_build <spec.json> <geom.bin> <ref_template.flver> <out.flver>");
            Environment.Exit(1);
        }

        string specPath = args[0];
        string binPath = args[1];
        string refPath = args[2];
        string outPath = args[3];

        var js = new JavaScriptSerializer();
        js.MaxJsonLength = int.MaxValue;
        var spec = (Dictionary<string, object>)js.DeserializeObject(File.ReadAllText(specPath, Encoding.UTF8));
        var refFlver = FLVER2.Read(refPath);

        var flver = new FLVER2();
        flver.Header.BigEndian = false;
        flver.Header.Version = refFlver.Header.Version; // 0x20021
        flver.Header.Unicode = true;
        flver.Header.Unk4A = refFlver.Header.Unk4A;
        flver.Header.Unk4C = refFlver.Header.Unk4C;
        flver.Header.Unk5C = refFlver.Header.Unk5C;
        flver.Header.Unk5D = refFlver.Header.Unk5D;
        flver.Header.Unk68 = refFlver.Header.Unk68;
        flver.Header.SpecialModifier = refFlver.Header.SpecialModifier;
        flver.Header.Unk74 = (refFlver.Header.Unk74 != 0) ? refFlver.Header.Unk74 : 16;

        // 1. Build Nodes & Skeletons from spec["nodes"]
        var nodesObj = (object[])spec["nodes"];
        int nNodes = nodesObj.Length;
        var nodeNameToIdx = new Dictionary<string, int>(StringComparer.Ordinal);
        var childrenOf = new List<int>[nNodes];
        for (int i = 0; i < nNodes; i++) childrenOf[i] = new List<int>();

        for (int i = 0; i < nNodes; i++)
        {
            var nd = (Dictionary<string, object>)nodesObj[i];
            string nm = (string)nd["name"];
            int par = ToI(nd["parent"]);
            var t = (object[])nd["translation"];
            var r = (object[])nd["rotation_euler"];
            var s = (object[])nd["scale"];
            nodeNameToIdx[nm] = i;
            if (par >= 0) childrenOf[par].Add(i);

            var node = new FLVER.Node();
            node.Name = nm;
            node.ParentIndex = (short)par;
            node.FirstChildIndex = -1;
            node.NextSiblingIndex = -1;
            node.PreviousSiblingIndex = -1;
            node.Translation = new Vector3(ToF(t[0]), ToF(t[1]), ToF(t[2]));
            node.Rotation = new Vector3(ToF(r[0]), ToF(r[1]), ToF(r[2]));
            node.Scale = new Vector3(ToF(s[0]), ToF(s[1]), ToF(s[2]));
            node.Flags = nd.ContainsKey("flags") ? (FLVER.Node.NodeFlags)ToI(nd["flags"]) : FLVER.Node.NodeFlags.Bone;
            node.BoundingBoxMin = new Vector3(0, 0, 0);
            node.BoundingBoxMax = new Vector3(0, 0, 0);
            flver.Nodes.Add(node);
        }

        // Fill sibling/firstChild links deterministically
        var roots = new List<int>();
        for (int i = 0; i < nNodes; i++)
        {
            if (flver.Nodes[i].ParentIndex == -1) roots.Add(i);
            var ch = childrenOf[i];
            if (ch.Count > 0)
            {
                flver.Nodes[i].FirstChildIndex = (short)ch[0];
                for (int c = 0; c < ch.Count; c++)
                {
                    flver.Nodes[ch[c]].PreviousSiblingIndex = (c > 0) ? (short)ch[c - 1] : (short)-1;
                    flver.Nodes[ch[c]].NextSiblingIndex = (c + 1 < ch.Count) ? (short)ch[c + 1] : (short)-1;
                }
            }
        }
        for (int r = 0; r < roots.Count; r++)
        {
            flver.Nodes[roots[r]].PreviousSiblingIndex = (r > 0) ? (short)roots[r - 1] : (short)-1;
            flver.Nodes[roots[r]].NextSiblingIndex = (r + 1 < roots.Count) ? (short)roots[r + 1] : (short)-1;
        }

        // Mirror FLVER2.Skeletons (BaseSkeleton & AllSkeletons)
        flver.Skeletons = new FLVER2.SkeletonSet();
        for (int i = 0; i < nNodes; i++)
        {
            var n = flver.Nodes[i];
            var sb1 = new FLVER2.SkeletonSet.Bone(i);
            sb1.ParentIndex = n.ParentIndex;
            sb1.FirstChildIndex = n.FirstChildIndex;
            sb1.NextSiblingIndex = n.NextSiblingIndex;
            sb1.PreviousSiblingIndex = n.PreviousSiblingIndex;
            flver.Skeletons.BaseSkeleton.Add(sb1);

            var sb2 = new FLVER2.SkeletonSet.Bone(i);
            sb2.ParentIndex = n.ParentIndex;
            sb2.FirstChildIndex = n.FirstChildIndex;
            sb2.NextSiblingIndex = n.NextSiblingIndex;
            sb2.PreviousSiblingIndex = n.PreviousSiblingIndex;
            flver.Skeletons.AllSkeletons.Add(sb2);
        }

        // 2. Copy and remap Dummies from refFlver by bone name
        // The dummy parent is a mesh-space reference, not the animated attachment bone.
        // Convert a reference marker through the attachment bind frames. Positions contain translation,
        // orientation vectors do not. Refuse any unknown nodes instead of defaulting the marker to Pelvis.
        var sourceWorld = ComputeWorldMatrices(refFlver.Nodes);
        var customWorld = ComputeWorldMatrices(flver.Nodes);
        foreach (var rd in refFlver.Dummies)
        {
            var d = new FLVER.Dummy();
            d.Position = rd.Position;
            d.Forward = rd.Forward;
            d.Upward = rd.Upward;
            d.ReferenceID = rd.ReferenceID;
            d.Color = rd.Color;
            d.Flag1 = rd.Flag1;
            d.UseUpwardVector = rd.UseUpwardVector;
            d.Unk30 = rd.Unk30;
            d.Unk34 = rd.Unk34;
            d.ParentBoneIndex = RemapBone(rd.ParentBoneIndex, refFlver.Nodes, nodeNameToIdx);
            d.AttachBoneIndex = RemapBone(rd.AttachBoneIndex, refFlver.Nodes, nodeNameToIdx);
            if (d.ParentBoneIndex < 0 || d.AttachBoneIndex < 0)
                throw new InvalidDataException("CC attachment is missing an explicit bone");
            Matrix4x4 sourceInv, parentInv;
            if(!Matrix4x4.Invert(sourceWorld[rd.AttachBoneIndex],out sourceInv) ||
               !Matrix4x4.Invert(customWorld[d.ParentBoneIndex],out parentInv))
                throw new InvalidDataException("Noninvertible marker transform");
            var conversion = sourceWorld[rd.ParentBoneIndex] * sourceInv * customWorld[d.AttachBoneIndex] * parentInv;
            d.Position = Vector3.Transform(rd.Position,conversion);
            d.Forward = Vector3.TransformNormal(rd.Forward,conversion);
            d.Upward = Vector3.TransformNormal(rd.Upward,conversion);
            flver.Dummies.Add(d);
        }

        // 3. Helper to create per-material GXList matching reference GX00(u4=102, 40 bytes)
        Func<FLVER2.GXList> makeGx = () =>
        {
            var gx = new FLVER2.GXList();
            if (refFlver.GXLists.Count > 0 && refFlver.GXLists[0].Count > 0)
            {
                foreach (var gi in refFlver.GXLists[0])
                    gx.Add(new FLVER2.GXItem(gi.ID, gi.Unk04, (byte[])gi.Data.Clone()));
            }
            else
            {
                byte[] gxBytes = new byte[40];
                gxBytes[12] = 0xFF; gxBytes[13] = 0xFF; gxBytes[14] = 0xFF; gxBytes[15] = 0xFF;
                gx.Add(new FLVER2.GXItem("GX00", 102, gxBytes));
            }
            return gx;
        };

        // 4. Create the exact 7 Nightreign BufferLayouts with distinct canonical Stream indices
        // Verified against Hiro 7800, Portable 8400, Portable 8706:
        // Pos=0, Normal=1, Tangent=2, Color=4, BoneIndices=5, BoneWeights=6, UV=7
        var blTypes = new Tuple<FLVER.LayoutSemantic, FLVER.LayoutType, short>[] {
            Tuple.Create(FLVER.LayoutSemantic.Position, FLVER.LayoutType.Float3, (short)0),
            Tuple.Create(FLVER.LayoutSemantic.Normal, FLVER.LayoutType.UByte4, (short)1),
            Tuple.Create(FLVER.LayoutSemantic.Tangent, FLVER.LayoutType.UByte4, (short)2),
            Tuple.Create(FLVER.LayoutSemantic.BoneIndices, FLVER.LayoutType.UByte4, (short)5),
            Tuple.Create(FLVER.LayoutSemantic.BoneWeights, FLVER.LayoutType.UByte4Norm, (short)6),
            Tuple.Create(FLVER.LayoutSemantic.UV, FLVER.LayoutType.Short4, (short)7),
            Tuple.Create(FLVER.LayoutSemantic.VertexColor, FLVER.LayoutType.UByte4Norm, (short)4),
        };
        for (int i = 0; i < blTypes.Length; i++)
        {
            var bl = new FLVER2.BufferLayout();
            bl.Add(new FLVER.LayoutMember(blTypes[i].Item2, blTypes[i].Item1, 0, blTypes[i].Item3, 0));
            flver.BufferLayouts.Add(bl);
        }

        // 5. Materials (CRITICAL: set mat.Index = i and unique GXList mat.GXIndex = i,
        //    matching official Hiro/Chisa/Claude FLVERs! Leaving Index=0 binds Mat[0] onto all meshes!)
        var matsObj = (object[])spec["materials"];
        for (int i = 0; i < matsObj.Length; i++)
        {
            var md = (Dictionary<string, object>)matsObj[i];
            flver.GXLists.Add(makeGx());
            var mat = new FLVER2.Material();
            mat.Name = (string)md["name"];
            mat.MTD = (string)md["mtd"];
            mat.Index = i;
            mat.GXIndex = i;
            var texs = (object[])md["textures"];
            foreach (Dictionary<string, object> td in texs)
            {
                var tex = new FLVER2.Texture();
                tex.Type = (string)td["type"];
                tex.Path = (string)td["path"];
                tex.Scale = new Vector2(1, 1);
                tex.Unk10 = td.ContainsKey("unk10") ? (byte)ToI(td["unk10"]) : (byte)0;
                tex.Unk11 = td.ContainsKey("unk11") ? ToB(td["unk11"]) : false;
                mat.Textures.Add(tex);
            }
            flver.Materials.Add(mat);
        }

        // 6. Meshes & Geometry from geom.bin
        // Binary layout per mesh (little-endian):
        //   vert_count vertices, each:
        //     3f pos, 3f normal, 4f tangent, 4f uv(u0,v0,u1,v1), 4B color(rgba), 4B bone_idx, 4f bone_wt (64 bytes)
        //   idx_count uint32 triangle indices
        Vector3 gMin = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
        Vector3 gMax = new Vector3(float.MinValue, float.MinValue, float.MinValue);
        bool hasAnyVert = false;

        // Track per-bone bounding boxes in world space (approx) or node bbox
        var boneMin = new Vector3[nNodes];
        var boneMax = new Vector3[nNodes];
        var boneHas = new bool[nNodes];
        for (int i = 0; i < nNodes; i++)
        {
            boneMin[i] = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
            boneMax[i] = new Vector3(float.MinValue, float.MinValue, float.MinValue);
        }

        // Compute world inverse matrices of nodes for local bone bounding boxes
        var worldMats = ComputeWorldMatrices(flver.Nodes);
        var invWorldMats = new Matrix4x4[nNodes];
        for (int i = 0; i < nNodes; i++)
            Matrix4x4.Invert(worldMats[i], out invWorldMats[i]);

        int defaultMeshNode = nodeNameToIdx.ContainsKey("Master") ? nodeNameToIdx["Master"] : 0;
        for (int i = 0; i < flver.Nodes.Count; i++)
        {
            if (flver.Nodes[i].Name.EndsWith("MeshCarrier", StringComparison.Ordinal))
            {
                defaultMeshNode = i;
                break;
            }
        }

        using (var br = new BinaryReader(File.OpenRead(binPath)))
        {
            var meshesObj = (object[])spec["meshes"];
            for (int mi = 0; mi < meshesObj.Length; mi++)
            {
                var md = (Dictionary<string, object>)meshesObj[mi];
                int matIdx = ToI(md["material_index"]);
                string mtdCheck = flver.Materials[matIdx].MTD ?? "";
                bool isWuwaMtd = mtdCheck.StartsWith("NRHIRO_WW_", StringComparison.OrdinalIgnoreCase);
                bool cull = isWuwaMtd ? false : (md.ContainsKey("cull_backfaces") ? ToB(md["cull_backfaces"]) : false);
                int vCount = ToI(md["vert_count"]);
                int iCount = ToI(md["idx_count"]);

                var mesh = new FLVER2.Mesh();
                mesh.Dynamic = 1;
                mesh.MaterialIndex = matIdx;
                mesh.NodeIndex = defaultMeshNode;
                for (int b = 0; b < 7; b++)
                    mesh.VertexBuffers.Add(new FLVER2.VertexBuffer(b));

                Vector3 mMin = new Vector3(float.MaxValue, float.MaxValue, float.MaxValue);
                Vector3 mMax = new Vector3(float.MinValue, float.MinValue, float.MinValue);

                var verts = new List<FLVER.Vertex>(vCount);
                for (int vi = 0; vi < vCount; vi++)
                {
                    float px = br.ReadSingle(), py = br.ReadSingle(), pz = br.ReadSingle();
                    float nx = br.ReadSingle(), ny = br.ReadSingle(), nz = br.ReadSingle();
                    float tx = br.ReadSingle(), ty = br.ReadSingle(), tz = br.ReadSingle(), tw = br.ReadSingle();
                    float u0 = br.ReadSingle(), v0 = br.ReadSingle(), u1 = br.ReadSingle(), v1 = br.ReadSingle();
                    byte cr = br.ReadByte(), cg = br.ReadByte(), cb = br.ReadByte(), ca = br.ReadByte();
                    byte b0 = br.ReadByte(), b1 = br.ReadByte(), b2 = br.ReadByte(), b3 = br.ReadByte();
                    float w0 = br.ReadSingle(), w1 = br.ReadSingle(), w2 = br.ReadSingle(), w3 = br.ReadSingle();

                    var pos = new Vector3(px, py, pz);
                    mMin = Vector3.Min(mMin, pos);
                    mMax = Vector3.Max(mMax, pos);
                    gMin = Vector3.Min(gMin, pos);
                    gMax = Vector3.Max(gMax, pos);
                    hasAnyVert = true;

                    var v = new FLVER.Vertex();
                    v.Position = pos;
                    v.Normal = new Vector3(nx, ny, nz);
                    v.NormalW = 0;
                    v.Tangents.Add(new Vector4(tx, ty, tz, tw));
                    v.UVs.Add(new Vector3(u0, v0, 0f));
                    v.UVs.Add(new Vector3(u1, v1, 0f));
                    v.Colors.Add(new FLVER.VertexColor(ca / 255f, cr / 255f, cg / 255f, cb / 255f));
                    var vbi = new FLVER.VertexBoneIndices();
                    vbi[0] = b0; vbi[1] = b1; vbi[2] = b2; vbi[3] = b3;
                    v.BoneIndices = vbi;
                    var vbw = new FLVER.VertexBoneWeights();
                    vbw[0] = w0; vbw[1] = w1; vbw[2] = w2; vbw[3] = w3;
                    v.BoneWeights = vbw;
                    verts.Add(v);

                    // Update bone local bounding boxes
                    int[] bis = { b0, b1, b2, b3 };
                    float[] bws = { w0, w1, w2, w3 };
                    for (int k = 0; k < 4; k++)
                    {
                        if (bws[k] > 0.01f && bis[k] < nNodes)
                        {
                            int bi = bis[k];
                            var lp = Vector3.Transform(pos, invWorldMats[bi]);
                            boneMin[bi] = Vector3.Min(boneMin[bi], lp);
                            boneMax[bi] = Vector3.Max(boneMax[bi], lp);
                            boneHas[bi] = true;
                        }
                    }
                }
                // For NRHIRO_WW_* (NRWWChisa) materials, encode position-averaged smooth octahedral normals
                // into UV1 using Hiro's exact Short4 packing: u1=(width<<8)|octX, v1=octY (width=0 => clean no-outline bleed).
                string matMtd = flver.Materials[matIdx].MTD ?? "";
                if (matMtd.StartsWith("NRHIRO_WW_", StringComparison.OrdinalIgnoreCase))
                {
                    var smoothSum = new Dictionary<long, Vector3>(verts.Count);
                    for (int vi = 0; vi < verts.Count; vi++)
                    {
                        var p = verts[vi].Position;
                        long pk = QuantPosKey(p);
                        Vector3 acc;
                        if (smoothSum.TryGetValue(pk, out acc))
                            smoothSum[pk] = acc + verts[vi].Normal;
                        else
                            smoothSum[pk] = verts[vi].Normal;
                    }
                    int outlineWidthByte = 0;
                    for (int vi = 0; vi < verts.Count; vi++)
                    {
                        var v = verts[vi];
                        Vector3 sn = smoothSum[QuantPosKey(v.Position)];
                        if (sn.LengthSquared() < 1e-4f) sn = v.Normal;
                        else sn = Vector3.Normalize(sn);
                        int ox, oy;
                        EncodeOctahedralNormal(sn, out ox, out oy);
                        int u1Raw = (outlineWidthByte << 8) | ox;
                        int v1Raw = oy;
                        v.UVs[1] = new Vector3(u1Raw / 2048f, v1Raw / 2048f, 0f);
                    }
                }
                mesh.Vertices = verts;

                var indices = new List<int>(iCount);
                for (int ii = 0; ii < iCount; ii++)
                    indices.Add((int)br.ReadUInt32());

                // Nightreign D3D12 FLVER2 canonical front-face winding for PBR C[AMSN] meshes
                // (verified on vanilla AM_M_1190.flver pos=1/neg=7487 and BD_M_8706.flver pos=14/neg=66916):
                // cross(v1 - v0, v2 - v0) dot avgNormal < 0. Flip (i1, i2) if exported with opposite winding
                // so CullBackfaces=true and SV_IsFrontFace normal orientation face outward!
                if (!isWuwaMtd)
                {
                    int posDot = 0, negDot = 0;
                    for (int t = 0; t + 2 < indices.Count; t += 3)
                    {
                        var v0 = verts[indices[t]];
                        var v1 = verts[indices[t + 1]];
                        var v2 = verts[indices[t + 2]];
                        var cr = Vector3.Cross(v1.Position - v0.Position, v2.Position - v0.Position);
                        if (cr.LengthSquared() < 1e-12f) continue;
                        var n = v0.Normal + v1.Normal + v2.Normal;
                        if (Vector3.Dot(cr, n) > 0f) posDot++; else negDot++;
                    }
                    if (posDot > negDot)
                    {
                        for (int t = 0; t + 2 < indices.Count; t += 3)
                        {
                            int tmp = indices[t + 1];
                            indices[t + 1] = indices[t + 2];
                            indices[t + 2] = tmp;
                        }
                    }
                }

                // Emit all 6 Nightreign FaceSets (Main, MotionBlur, Lod1, Lod1+MB, Lod2, Lod2+MB)
                FLVER2.FaceSet.FSFlags[] fsFlags = {
                    FLVER2.FaceSet.FSFlags.None,
                    FLVER2.FaceSet.FSFlags.MotionBlur,
                    FLVER2.FaceSet.FSFlags.LodLevel1,
                    FLVER2.FaceSet.FSFlags.LodLevel1 | FLVER2.FaceSet.FSFlags.MotionBlur,
                    FLVER2.FaceSet.FSFlags.LodLevel2,
                    FLVER2.FaceSet.FSFlags.LodLevel2 | FLVER2.FaceSet.FSFlags.MotionBlur,
                };
                foreach (var flg in fsFlags)
                {
                    var fs = new FLVER2.FaceSet();
                    fs.Flags = flg;
                    fs.TriangleStrip = false;
                    fs.CullBackfaces = cull;
                    fs.Unk06 = 0;
                    fs.Indices = new List<int>(indices);
                    mesh.FaceSets.Add(fs);
                }

                // Nightreign FLVER2 v0x20021 Mesh.BoundingBox layout (verified exact on Hiro/Chisa/Remielle/Claude):
                // Min = half-extents, Max = <0,0,0>, Unk = center
                mesh.BoundingBox = new FLVER2.Mesh.BoundingBoxes();
                mesh.BoundingBox.Min = (mMax - mMin) * 0.5f;
                mesh.BoundingBox.Max = Vector3.Zero;
                mesh.BoundingBox.Unk = (mMin + mMax) * 0.5f;
                flver.Meshes.Add(mesh);
            }
        }

        if (hasAnyVert)
        {
            flver.Header.BoundingBoxMin = gMin;
            flver.Header.BoundingBoxMax = gMax;
        }
        else
        {
            flver.Header.BoundingBoxMin = new Vector3(-0.5f, 0f, -0.5f);
            flver.Header.BoundingBoxMax = new Vector3(0.5f, 1.7f, 0.5f);
        }

        for (int i = 0; i < nNodes; i++)
        {
            if (boneHas[i])
            {
                flver.Nodes[i].BoundingBoxMin = boneMin[i];
                flver.Nodes[i].BoundingBoxMax = boneMax[i];
            }
        }

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outPath)));
        flver.Write(outPath);
        Console.WriteLine(string.Format("Built FLVER2: {0} | Nodes={1} Mats={2} Meshes={3} TotalVerts={4}",
            outPath, flver.Nodes.Count, flver.Materials.Count, flver.Meshes.Count, flver.Meshes.Sum(m => m.Vertices.Count)));
    }

    static short RemapBone(short oldIdx, List<FLVER.Node> refNodes, Dictionary<string, int> newMap)
    {
        if (oldIdx < 0 || oldIdx >= refNodes.Count) return -1;
        string nm = refNodes[oldIdx].Name;
        int ni;
        if (newMap.TryGetValue(nm, out ni)) return (short)ni;
        if (nm.EndsWith("MeshCarrier", StringComparison.Ordinal) && newMap.TryGetValue("MeshCarrier", out ni)) return (short)ni;
        throw new InvalidDataException("No mapped bone for "+nm);
    }

    static long QuantPosKey(Vector3 p)
    {
        long x = (long)Math.Round(p.X * 10000.0) + 1000000L;
        long y = (long)Math.Round(p.Y * 10000.0) + 1000000L;
        long z = (long)Math.Round(p.Z * 10000.0) + 1000000L;
        return (x << 42) ^ (y << 21) ^ z;
    }

    static void EncodeOctahedralNormal(Vector3 n, out int oxByte, out int oyByte)
    {
        float l1 = Math.Abs(n.X) + Math.Abs(n.Y) + Math.Abs(n.Z);
        if (l1 < 1e-8f) { oxByte = 128; oyByte = 128; return; }
        float ox = n.X / l1;
        float oy = n.Y / l1;
        if (n.Z < 0f)
        {
            float nx = (1f - Math.Abs(oy)) * (ox >= 0f ? 1f : -1f);
            float ny = (1f - Math.Abs(ox)) * (oy >= 0f ? 1f : -1f);
            ox = nx; oy = ny;
        }
        oxByte = Math.Max(0, Math.Min(255, (int)Math.Round((ox * 0.5f + 0.5f) * 255f)));
        oyByte = Math.Max(0, Math.Min(255, (int)Math.Round((oy * 0.5f + 0.5f) * 255f)));
    }

    static Matrix4x4[] ComputeWorldMatrices(List<FLVER.Node> nodes)
    {
        var wm = new Matrix4x4[nodes.Count];
        for (int i = 0; i < nodes.Count; i++)
        {
            var n = nodes[i];
            // FLVER local matrix: S * Rx * Rz * Ry * T (row-vector convention in System.Numerics.Matrix4x4)
            var m = Matrix4x4.CreateScale(n.Scale)
                  * Matrix4x4.CreateRotationX(n.Rotation.X)
                  * Matrix4x4.CreateRotationZ(n.Rotation.Z)
                  * Matrix4x4.CreateRotationY(n.Rotation.Y)
                  * Matrix4x4.CreateTranslation(n.Translation);
            wm[i] = (n.ParentIndex >= 0 && n.ParentIndex < i) ? (m * wm[n.ParentIndex]) : m;
        }
        return wm;
    }
}
