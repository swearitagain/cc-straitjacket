using System;
using System.Windows;
using System.Windows.Media;

// Vector insignia for a source-only build. The full installer can embed
// local portraits without putting its textures in the tools repository.
internal sealed partial class Manager {
    static readonly string[] emblems = {
        "M30,48 L47,30 81,30 98,48 64,100 Z M30,48 L98,48 M47,30 L54,48 64,100 74,48 81,30 M54,48 L64,30 74,48",
        "M18,38 Q38,36 58,50 L64,72 70,50 Q90,36 110,38 L87,62 76,87 64,98 52,87 41,62 Z M25,45 L49,56 59,79 M103,45 L79,56 69,79 M45,63 L32,63 50,75 M83,63 L96,63 78,75",
        "M58,54 Q27,30 19,42 L23,72 Q37,79 58,64 L70,64 Q91,79 105,72 L109,42 Q101,30 70,54 Z M58,52 L58,66 70,66 70,52 Z M51,69 L36,94 48,91 51,99 64,67 77,99 80,91 92,94 77,69 M41,54 L57,59 M87,54 L71,59",
        "M20,50 Q47,24 76,30 Q106,34 108,69 L96,93 Q87,75 68,67 Q45,56 20,50 Z M20,50 Q66,47 94,75 M53,34 Q84,34 100,57 M74,69 Q72,85 56,96 Q85,94 86,77",
        "M42,32 L51,27 Q53,46 64,46 Q75,46 77,27 L86,32 78,54 Q78,67 106,89 Q84,105 64,98 Q44,105 22,89 Q50,66 50,54 Z M50,54 L64,62 78,54 M45,96 Q56,82 58,60 M83,96 Q72,82 70,60 M64,63 L64,97",
        "M76,22 A41,41 0 1 0 105,78 A36,36 0 0 1 76,22 Z M84,38 Q86,52 97,54 Q86,56 84,70 Q82,56 71,54 Q82,52 84,38 Z M46,72 L52,82 46,92 40,82 Z"
    };
    static ImageSource Insignia(int index) {
        var page = new DrawingGroup();
        using(var d = page.Open()) {
            d.DrawRectangle(Brushes.Transparent, null, new Rect(0,0,128,128));
            var edge = new Pen(ColorOf("#69DFD3AC"), .9);
            d.DrawEllipse(null,edge,new Point(64,64),52,52);
            var line = new Pen(ColorOf("#FFF1C9"),2.3);
            line.LineJoin=PenLineJoin.Round;
            d.DrawGeometry(ColorOf("#220F1220"),line,Geometry.Parse(emblems[Math.Max(0,index)]));
            d.DrawGeometry(ColorOf("#F8DA9F"),null,Geometry.Parse("M64,5 L68,12 64,19 60,12 Z M64,109 L68,116 64,123 60,116 Z"));
        }
        var result=new DrawingImage(page);
        result.Freeze();
        return result;
    }
}