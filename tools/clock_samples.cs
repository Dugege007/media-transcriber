// Development-only calibration. No desktop/window access, temporary images or captured text.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.Drawing.Text;
using System.Runtime.InteropServices;
using Windows.Media.Ocr;

internal static class ClockSamples {
    [DllImport("kernel32.dll")] static extern uint SetErrorMode(uint mode);

    static int Check(OcrEngine engine, string name, int[] heights, string[] samples) {
        int correct=0, refused=0, wrong=0;
        foreach (var dark in new bool[] {false,true})
        foreach (int size in heights)
        using (var font=new Font(name,size,GraphicsUnit.Pixel))
        using (var b=new Bitmap(size*6+15,size*2,PixelFormat.Format32bppRgb)) {
            foreach (string sample in samples) {
                using (var g=Graphics.FromImage(b)) {
                    g.Clear(dark?Color.Black:Color.White);
                    g.TextRenderingHint=TextRenderingHint.AntiAliasGridFit;
                    g.DrawString(sample,font,dark?Brushes.White:Brushes.Black,7,4);
                }
                string expected=sample=="X4:20" || sample=="99:76" ? null : sample;
                string result=Clocks.Digits(engine,b);
                if (result==expected) ++correct;
                else if (result==null) ++refused;
                else ++wrong;
            }
        }
        Console.WriteLine("{0} correct={1} refused={2} wrong={3}",name,correct,refused,wrong);
        return refused+wrong;
    }

    static int Main() {
        SetErrorMode(0x8003);
        try {
            var engine=OcrEngine.TryCreateFromUserProfileLanguages();
            if (engine==null) return 2;
            Console.WriteLine("OCR "+engine.RecognizerLanguage.LanguageTag);
            int errors=Check(engine,"Segoe UI",new int[]{14,18,24,32},new string[]{
                "00:00","00:08","45:20","59:59","1:00:00","01:58:35","-01:13:15","-03:36","X4:20","99:76"});
            errors+=Check(engine,"Arial",new int[]{15,17,22,28},new string[]{
                "00:02","12:13","30:12","59:58","1:00:01","02:44:52","-01:13:13","-05:42","X4:20","99:76"});
            return errors==0 ? 0 : 1;
        } catch (Exception) {
            Console.WriteLine("Local OCR unavailable");
            return 2;
        }
    }
}
