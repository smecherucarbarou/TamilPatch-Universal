// Local stock Magic-RDR round trip. No keys, flag changes or custom archive codec.
using System;
using System.IO;
using System.Collections.Generic;
using System.Security.Cryptography;
using Magic_RDR;
using Magic_RDR.RPF;

class MagicRoundtrip {
    static Dictionary<long, List<Tuple<string, byte[], byte[]>>> LoadReplacements(string[] args) {
        var map = new Dictionary<long, List<Tuple<string, byte[], byte[]>>>();
        if (args == null || args.Length <= 2) return map;
        var pairs = new List<Tuple<string, string>>();
        if (args.Length == 3 && args[2].StartsWith("@")) {
            foreach (var rawLine in File.ReadAllLines(args[2].Substring(1))) {
                var line = rawLine.Trim();
                if (line.Length == 0) continue;
                var parts = line.Split('\t');
                if (parts.Length != 2) throw new InvalidDataException("bad manifest line");
                pairs.Add(Tuple.Create(parts[0], parts[1]));
            }
        } else {
            for (int j = 2; j < args.Length; j += 2) {
                pairs.Add(Tuple.Create(args[j], args[j + 1]));
            }
        }
        foreach (var pair in pairs) {
            var orig = File.ReadAllBytes(pair.Item1);
            var edit = File.ReadAllBytes(pair.Item2);
            List<Tuple<string, byte[], byte[]>> bucket;
            if (!map.TryGetValue(orig.Length, out bucket)) {
                bucket = new List<Tuple<string, byte[], byte[]>>();
                map[orig.Length] = bucket;
            }
            bucket.Add(Tuple.Create(Path.GetFileName(pair.Item1), orig, edit));
        }
        return map;
    }

    static List<string> Snapshot(RPF6 archive, Stream input, Dictionary<long, List<Tuple<string, byte[], byte[]>>> replacements) {
        var result = new List<string>();
        using (var hash = SHA256.Create()) {
            foreach (var e in archive.TOC.Entries) {
                string id = e.NameOffset.ToString("X8");
                if (e.IsDirectory) {
                    var d = e.AsDirectory;
                    result.Add(id+" dir "+d.Flags+" "+d.ContentEntryIndex+" "+d.ContentEntryCount+" "+d.UNK);
                } else {
                    var f = e.AsFile;
                    input.Position = f.GetOffset();
                    var bytes = new BinaryReader(input).ReadBytes(f.SizeInArchive);
                    if (bytes.Length != f.SizeInArchive) throw new EndOfStreamException();
                    List<Tuple<string, byte[], byte[]>> bucket;
                    if (replacements != null && replacements.TryGetValue(bytes.Length, out bucket)) {
                        foreach (var item in bucket) {
                            if (!System.Linq.Enumerable.SequenceEqual(item.Item2, bytes)) continue;
                            var edit = item.Item3;
                            if (edit.Length==0) throw new InvalidDataException("empty input "+id);
                            if (f.FlagInfo.IsResource) {
                                if (edit.Length < 12 || bytes.Length < 12 ||
                                    !System.Linq.Enumerable.SequenceEqual(System.Linq.Enumerable.Take(edit, 8),
                                        System.Linq.Enumerable.Take(bytes, 8)))
                                    throw new InvalidDataException("unexpected resource header "+id);
                                uint oldFlags = BitConverter.ToUInt32(bytes, 8);
                                uint newFlags = BitConverter.ToUInt32(edit, 8);
                                if (newFlags != oldFlags) {
                                    bool validExpand =
                                        f.FlagInfo.Flag2 == 0 &&
                                        unchecked((uint)f.FlagInfo.Flag1) == oldFlags &&
                                        (oldFlags >> 30) == 3u &&
                                        (oldFlags & 0x3FFF8000u) == 0u &&
                                        (newFlags & ~2047u) == (oldFlags & ~2047u) &&
                                        (newFlags & 2047u) >= (oldFlags & 2047u) &&
                                        (newFlags & 2047u) <= 2047u;
                                    if (!validExpand)
                                        throw new InvalidDataException("unexpected resource flags "+id);
                                    f.FlagInfo.Flag1 = unchecked((int)newFlags);
                                }
                            } else {
                                if (f.FlagInfo.IsCompressed || f.FlagInfo.GetTotalSize()!=bytes.Length)
                                    throw new InvalidDataException("unexpected input "+id);
                                f.FlagInfo.SetTotalSize(edit.Length,0);
                            }
                            f.KeepOffset = f.GetOffset();
                            e.SuperOwner.CustomDataStream = new MemoryStream(edit,false);
                            e.SuperOwner.ReadBackFromRPF = false;
                            bytes = edit;
                            Console.WriteLine("replacement="+item.Item1+" "+id);
                            break;
                        }
                    }
                    result.Add(id+" "+(f.FlagInfo.IsResource ? f.ResourceType : 0)+" "+f.FlagInfo.Flag1+" "+f.FlagInfo.Flag2+" "+
                               BitConverter.ToString(hash.ComputeHash(bytes)));
                }
            }
        }
        return result;
    }

    static int Main(string[] args) {
        AppGlobals.SetPlatform(AppGlobals.PlatformEnum.Switch);
        RPF6FileNameHandler.LoadNames();
        var replacements = LoadReplacements(args);
        using (var src = File.OpenRead(args[0]))
        using (var dst = new FileStream(args[1],FileMode.CreateNew,FileAccess.ReadWrite)) {
            var a = new RPF6(src);
            if (a.Header.EncFlag != -3 || a.Header.DebugDataOffset <= 0) throw new InvalidDataException();
            long debug = 8L*a.Header.DebugDataOffset;
            var before = Snapshot(a,src,replacements);
            Console.WriteLine("entries={0} debug={1} tail={2}",before.Count,debug,src.Length-debug);

            foreach (var s in a.TOC.SuperEntries)
                if (s.IsDir) s.Children.Sort((x,y) =>
                    (x.IsDir ? x.Entry.AsDirectory.ContentEntryIndex : int.MaxValue).CompareTo(
                     y.IsDir ? y.Entry.AsDirectory.ContentEntryIndex : int.MaxValue));
            a.Write(dst);
            Console.WriteLine("written={0}",dst.Length);
            if (debug>=src.Length || dst.Length%2048!=0) throw new InvalidDataException();
            src.Position=debug;
            dst.Position=dst.Length;
            a.Header.DebugDataOffset=checked((int)(dst.Length/8));
            src.CopyTo(dst);
            dst.Position=0;
            RPF6.RPF6Header.WriteHeader(new Pik.IO.PikIO(dst,Pik.IO.PikIO.Endianess.Big),a.Header);
            dst.Flush();
            dst.Position=0;
            var b = new RPF6(dst);
            var after = Snapshot(b,dst,null);
            if (b.Header.DebugDataOffset!=a.Header.DebugDataOffset) throw new InvalidDataException();
            int differences=0;
            for (int i=0;i<before.Count;i++) {
                if (before[i]==after[i]) continue;
                if (++differences<=3) Console.WriteLine("{0}: {1} => {2}",i,before[i],after[i]);
            }
            Console.WriteLine("differences={0}",differences);
            return differences==0 && before.Count==after.Count && b.Header.EncFlag==-3 ? 0 : 1;
        }
    }
}
