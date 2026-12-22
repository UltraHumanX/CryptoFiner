"""CryptoFiner artwork. Rebuild with tools/build_icons.py."""
import base64
import zlib

NAMES = """
arrow_down check box_filled box_empty custom_equalizer contrast
stacks add upload bucket arrow_left_right dragable
more close subtract radio_filled radio_empty box_intermediate
checkbox-blank-circle-fill info error render download update
pause dropper
""".split()
INDEX = {name: i for i, name in enumerate(NAMES)}
_NATIVE = dict(CHECKMARK="check", INFO="info", ERROR="error", FILE_REFRESH="update", ADD="add")
_previews = None


def value(key):
    if _previews is None or key in ("NONE", "BLANK1"):
        return 0
    return _previews[_NATIVE[key]].icon_id


def pixels():
    return zlib.decompress(base64.b85decode(DATA))


def register():
    global _previews
    import bpy.utils.previews
    if bpy.app.background or _previews is not None:
        return
    import numpy as np
    masks = np.frombuffer(pixels(), np.uint8).reshape(-1, 32, 3, 32, 3).mean(axis=(2, 4))
    _previews = bpy.utils.previews.new()
    for name in sorted(set(_NATIVE.values())):
        icon = _previews.new(name)
        rgba = np.repeat((masks[INDEX[name]] / 255.).astype(np.float32), 4)
        icon.icon_size = (32, 32)
        icon.icon_pixels_float = rgba
        icon.image_size = (32, 32)
        icon.image_pixels_float = rgba


def unregister():
    global _previews
    if _previews is not None:
        import bpy.utils.previews
        bpy.utils.previews.remove(_previews)
        _previews = None


# Generated atlas
DATA = (
    b'c-rk<>y_%f4yA;YkP^}X>EO@-=>R%NI)DyH2c(0f1JXh0AnAY$^B@oWkZgH|`R?97&RU0ot;7#mmSlOg0ssI200000;4dQ1in1)S'
    b'I1GE*+`iDH^6b%*{X;?|OrKnDGh7o{`r)>~kOZX{6`-OQ6riRT6ELMe?RF<&0TcTEW89~`q<|^?7h57IKtV4lKuIqrKtnGjKua$p'
    b'z(6k{z)0^ez(VgUz)J5YfI#mffJE;ufJpBuAg0pK1(4U|l1x7nP*V8^I{j3@mCD~U=qCa?Du2bH9|ct8{_Q#R-vWBN-58(y{>(5l'
    b'x!(r>000000000000000004j=KwLD}TifiTAnef?E;$B}kPhL}9`48%LH#T&y|92pk(MARAXa8Rq+<N-EokD#@k!aGtL+%5yUGmH'
    b'^htPm5XP71|67rH^-THsifly}eyGua>dE%q-cc_&h&E5I{Wx6v7n#nj^BkIIrBL5Kezs0OBifHCUP7(2ng3x-|2c|G+|#n%E)sqG'
    b'Om^#DnmO+M=kea8Yf|q%9$QD*#>G=WCEhw8I6nmx;;pmj<BfRh%;&K~A2&0tX`3D`w~q^wiaEOWaZK#HTA}_Zcp6g|i~j4})?=~)'
    b'p7e3-z;7SfnNuH^q}EyVF=M$*7`Z1-sx-c9cw#O|B)44J%*P?j-XN1TiC%FMHHnO>Gz%g?V!0$*sn;-lEM*cA`uG^Sk2hhanVTwg'
    b'u_nXJf^ktD0=X!@O`<*!|MzkksC}O6Mih#F6`ybYDP92p0000000000?}&6?R87;U&yU~#P!(C~yrtc1cwgjX4!hF09ByO`1=~x{'
    b'VE>T7@}ej0jg6MRx6X!}0|u&dDZ4o$3rkNE;6YFEza@hYzuo`V-n?LQa~C&HnCC$>`0|?r0mqv+ilC2geu4c>0ES7>Nbom${+kH&'
    b'tCjvYUA|tg4;_g=WjBAn`})SN_vrxL<eEhDlHOy4R#tkFfQmVM=1S2npyBZ^HHuXLkN@<l!h1)4)t6OC1gYZ$F!yanUgH@2o5|oU'
    b'sRHQy<51qrgCBbl{_|p4o(MPz@Q>*;QTsAAPu~2KzO59x<?PF!sakvda1wTO;y<d#dukUz;vX|C=2@VVFm=?q^G_mWtv3BrqbVr-'
    b'<47qD7J^y;g+DS()z%__!v7>tTA7hiQ&9N76i;-uso>0w|LYNT7Lifck;Z3pH|1l!!DUiK#Q8fIt<j@ifQ<Q;X$1(Ghgwx6Wqxin'
    b'nnH?yqA4;8f8#D7cDJuc`_U*2|5H<JDE!sURlscHR*7zYhfN%1SCW11<$56OFH#x)^tbkR!S|=3_t%jCy)i|n4C~*RWcxWke*ByM'
    b'rD@Kq6Rdf=NguFve!xE&+`k&!KYSP9)CWC1c`|VrMHjk%{*Ija3VqIvkDPiAd%R*J+SN4ndh48ZxZdUU9U9)cKIgkNqIduR00000'
    b'bo|}?pQs3$|C0sH|B1rp|0Kx&p*Bu^-$1O_%Fz+s|8U=ac;x@|JHoJwra1-n{GZ93%87$I%IWz(nL2BL?i8Ws|6Euza;#lK%>UsY'
    b'bQ>LC1?lnGXJHdo{!hVIhy^46$K@E{^RTzUzshyws9%0%^KZMIVvNZ7KaJah*HH6+3O9c1&nutiA79^^|Kn&9q}2G)U*)$4IA{Yj'
    b'5dRAN;0HhW!4H1$|2V&OeTRKT;}2!uhPKZ`?=RAq<WJfCQRw~M^9^09eLeT)&F}56$AW0?{sH6WwzxUA(CE1+NSl0SUBl6#X~}Te'
    b'tCAx*PBljU57p@#6^#6!XzHz_IIg3qE18i0GfSu*nj%Y6&4j%FAuF2y!~CBlc>Yh#r|0GWY(wY&M2Fz{KieP4|2ZT72LJ#70002^'
    b'4<M<Ap^D|cr}hP<Qr}zRYg0Q&eNX4gN@c#Mb)*zB-}`C)QgO^zg(LBMOEfo{uaf#b$KQ>9CFVUFS4zUutcKWd<V-TcX~w8{$wHLm'
    b'SLG0r8!58#t8)mcPP^20np9UwiRjm~@@o?;TM_=k@qDGiMW*sfO-^%nyL*!-yUF?Vn4^Bw&odq){Vr^@+TA#s!pyHslS?>VZ06r6'
    b'oxyvC6SOq)e=E&y{&7cdpvHI{xl#MF8Q~!_|5Y7?`0jzLFTYN8(Bq?F`E7c=H@8nmADrqT<ki2iU9TV29eJgUPl{gmm|rnPuPei3'
    b'qyU&caemfB<!iWTud2M_s@Es_`MQ7T=lzwWpG|swmiq0uz8LlT^u6`9olJSz485)^Bw!4HamJlG24qfJXX*9$!jADU=Y77Ux5an{'
    b're2Syb$JMvv+(t9Ln^!RQ~VuUuk-l%dY#A5*Xt$A?&RzBg2m6*>pXt5UO%q9`Pq6s<AvVYdfmFuS>nPgY{KS`dREmMHa}CZ+xM}r'
    b'eSG08dVK!baVzUVEeHNZZ4a|vzmOAK=I?MJp3@5K|8eFI?H~K={=?Az)$cu4FZI2j_HVC}bKjp6x$gl0000000Kgj|$%>}=@OE6A'
    b'rpQDM+IU~Rgaw9bAIq?3+Op79=1m?IS5s>HweY)8dvC4O!z(Pb*!z&m47I5vJ^8Ywqtl>a)JSUiL+K?Bb~)_UA2jiLceps_J&c2L'
    b'{`>R4#W;!no!!p9DCm2&e<_;Rn9UsNd%gE+E`cs!dc^5$?7Dc`O4L4>#vpgLFYh?Tmp;+5Y9vh@nk{o$(T)^N9GaAgmg>BocP-sK'
    b'UahV6^VgaL3sXkx%tCz&J$ju5<;P&5y@d+Za8MP4J4UJjXVa!*h;#DI&0wpSwx=eyJRkq8dL_NyJQMwV!)xOkYQ|U5OBY;eilNYH'
    b'x`lw(mo%!0>NT9u(3X~GV4^Zj6-6r^i51lgLVSO(IDj2n*7xtPMuZ_+sov324gF~Rv3m5(V_CB>@+-dE<2$-I*!BK$k{Bf%mkpHI'
    b'MyDdy5$n$?K1ck8TE9!FW;dNqK(ZKV+9_;4;2)hWS0Y&Ri){57cIHWJt<P|^%@B2PuU*U(tqQV-%FOp=3DoycMGqzUm5DQw{E8;J'
    b'P=DW%GEiS`1Zx)k+qsU<rIuari`5S~JI*g^{gB1IbTL&wWK=6@dYjVN+^y~P6LS5KT9LS5*U!(yOKYw~tjH|*eyN_hJ}ObZ=3Nke'
    b'yeBtM{POse^*yFXb4wTd<oS;F9PBSWRJ<6*71KU6e)Yt(51%85uvd%o^Y(R5*b(h>`w&t#tnJ0e{27*CXHTwcTd=pwto_j>qlCI$'
    b'o^HqqStu#{G|MC@nBvMhGTlZKM-<JGbz!-UCXOg#j?UCX*po*NsrbyY3-0s4?4PL|{4?`CqoFqYd|U78z|u)rI1M};aQ9Z)Ed6_%'
    b'%E!N_Fw@#&mVWvt)9l!?@}B9ItVnH}Zyc!f2Uq_#=@l-n{_Pdzny!Ag@<C*l(B*#dg$K6Ui=rp%qhEYycYb+`{=5^4?|jXNZC=+O'
    b'c5_$P`4$OR00000004ggar%Kc0ChCm6Sc=pB+0HyF%n2F`m$_G-I?jq-^z{m=KLkUBrJXEl|Vab+eM<CEbZdiPP%rvJT5c7c(#+K'
    b'UF!VV3Q1nOwv(n^y5(jr-gOS`6f1KP`jhgx67>z%rCx%v_<(7XtK1svedCqAU0%1wogpb=fq~R6)^^ec;Ct82|Gb?#d;4_U&HuEW'
    b'O6`|=PP^#Z$>0Wk9IW(lirm|YaLgX-FV<hIzgT~<{$l;b`uk4nZ;}>88Y;AqlwVW(TFQ%9=#8t?;To*JSbyc#Uy*hqw~OHVE7VR&'
    b'b@N80e~Dzc2|%B;Qr$$LU4L&v_$~g>?c;Xu5u-+4a`vY;*Fw?QtyEC#8jambXc)3xvvp`Eo?XLir_LeSg4|Ay_8zgF{E|>C?bHb*'
    b'p=jI5y<I5nB$b?_Y^P2(Ip?dLzC?7VU?%iB&(}!(0RR9100000Kw^LKxN9xk{=&HyEfJ1)tuY@z*bBJUGJY5S(i%YXgKI79ci|sy'
    b'q#85MaH^&LKKzNxNlKUL8)yQD=Fi*@Q}Wb9AO-Q)`5QunLWsZlJN!wSW<^m{O*6f7tZAzIhgs^JOpq2uIiobh>zbx43f7cM9Rh_z'
    b'>Y~XwAh%T|99PpWRLmBl^1H^T-lcs)_wOooXrZ1p1J-$ds%w&%zOGMszIN3Q>-9Fz^Li%iPFdeS+^!{q8GloM{@nV4_5FA4tG{l4'
    b'hPKcD`u=5H*19nKe|`TO+CT8u{U@RQOU`#qy^DVjcTE8R0000000000zlE>(SJQmm9`_O7fBerc{<Y!8zcw89%q9Lsmyo)}N63DI'
    b'CUAV`7C8Rpcm#~>RxI84$=B3H7Z>^qy(CI>VmDEDh@gxBzz1=4y_yT&`_T`)dlR^*0!B|C7=otn5$`VoKls59e(?WS_@nIDyliQj'
    b'=9tM?wEE57kV!oKAh08H-Atwe&u`+F=mEoStP~kO+AO|aW&kDr35}K!s;1AxW>^-MUMV0G)e%`(`WFG2xbobGrC+U1BYhr3{bxbb'
    b'14jX&=s)l1?KZ1`Sg%(A0000000000e+Y4<t%58OAB&CY7yj|FN+=IP2TS(I)tA2)%7gf=_KA%z&<hNpvsOZPj^A@mg-g$fvajjd'
    b'>;t^}{LYZ8wD)BHGWsMNDylg3&H41LXQr4LiB1b=GW2>qmW8F45MU{GpM|CO6+kG}pM|CO5kS0XU@9QlB+~Q~0m)+`Hjyy>D4=DW'
    b'3ywH9NPG&|Fv59ionsd8eR6m2ZyYEE6!e3^1v_st<M780iJ2LL-zl{;BlAaYnX4_8Kl8iWp^zRtT>fid{##i7h?_yN$TTKD|H@5('
    b'JpWt(nLl+CVC8Qd5)UQ<3bJ-fIRbhzf8u1sCiKD$&%E<1!whExhBu?mirDm&go`s<z=pN4o@ATQ1Wc?A(x6Cq0w(lF?)wr1Oz1EC'
    b'{;~>~(nl+C0TcS3Ghv7VT<M7d-04XIeCP=R{OGL$GEaJofb8Z=KNpb5)6ZDu>wygYT);+Y1owW<luTh9M2#5zTtNHKztMgWq+eRp'
    b'*V)#xlkhZU5(mmm&=p&}NIBvX<zcpyoS!eMU+HC2;PR!HIbF#jK21I3c>rf|{B<dHf8K_3MaMXV2mk;800000Z;2=kYOFsTG{=BR'
    b'FCRPYYp`OtS>UryW#Ge9P1s`Yt2S`8_|T{20-yF<g+5LwlFMPp^OQ&yi8*Dq9FnG3(dH|kpI0R;W%Kue`C0AbkX0J@Vf%L#pSzIb'
    b'Gx+>^7yXd^J^g$MyuO59A49M2q3x5;ICmfJvVrU_AZX3HXbord4;cDUDO5;Bjn6Rh5b6!GpP8lf+LCVcVXmyn!ru5bi)_l%&rcSJ'
    b'(=QTPgEo#lKRFT9?Y!59Q#RH?04ooaf1Zg~!1o%M-@!8P!nO~qf1S>Ik;kX&d9T3pYqdHC=3ngs^M}^Y!Pl4I>tpcsJ-nI!m2TPx'
    b'bkv^i^x^D782SJJ00000008_I#K-n_YmYJYb5}3Kk@h(glPr*y^118NFP`-1bZygX+s|DzvF&rO$Dcgt(ed6XL+j64TK72@H;s?%'
    b'CgeK{&A+&&>tg%--TF85_zXS2W-Wc8e9p$<o900KoZknB`?FpSG4*o*0AT;X{(=1i`v>+9>>mICVE@4Wf&Byf2lfx_9{>OV00000'
    b'000000001h|0=jKFJ>%^8}nku!niRnW-N^BlV|$sxiJN9tbrR7;l@h1F)wZ`j2n~U#;QW|b7NlISXk)(4Lv?X&o6$=iyaH&#=O|E'
    b'FmB8Xu`mDt0000000000000000000!ku`0T+P}8Bf6e9YpwG*XO54{;+Sgv6{yU&(tUVmHuJxOr_tUh7D_D}NbA9VEE;?uhq=Wkz'
    b'!p43-(6qid`}t=j^b6HD3ct&<rWdlS#z#53%$`3!qgmv2IgFy#`-EaNy9A((r+<rQ^qpJ%>|}QR*K`;qvzybLFA<twlQ2BBz-I8g'
    b'7)><-$8nm;-OaU#eitv}QZshlM(M{mE$5${Jhk*9KcFmy&d#c*!4en$%I--od^H7KfY9w(8_6s62-86R=CY%TzF5iO^h$qPtwIWr'
    b'rC-ik7mI{NFDsx3+rNRwXW;pjXs;0+B=m#nlGVXqzeTM{Keyicc|m_V3DvGp5B!sA#gtQQ`Qx*L+%yPmpUmy6ezdRVD_SBl@TZHR'
    b'-g4xO%-JPim)THHF5aVbVSz_R>)m%`p7{F@PT%ILZydaA=+OJSvGsfHv!%Vj{<JgguRG`G&qx;Ra~Sa_@%eM$ScZ1=IgHK@19V$o'
    b'YQhS*sk?d$Zx#Rm000000000000000000309VBU*6-Ck9@r*}aAOE|5n5C(6>RVBiO*7mG7@DRmij>7pB3_80OGs``Ah%WJ#$QqS'
    b'2RHtK%HO;3_wUj^q5F3l*rm4)YX+?I{8ZN@F@0U1@_g;8AJ*$#p6B%)&tP)*_}~4*?RuR+g8~2m00000000000000G8c9}sMKG>S'
    b'Q)Hrk$#`GAxYUPgAIq?3T6cGqd6P%Q)#Mw#7JdgH_tsFuuy<!qTZ(_XO&#fvRM))I4bpK-_x-p0q4aVp_j1^+KWO6h?r`xvsk=C%'
    b'dH%ONKltzLbBc3D-{;Cf80EdIfXvSRDuFIw8b3N4yDmOE#E+&YqIb40@A#*sTULRGgnLNws5#TBeccOdqNVKO8k4iGDWi4h#Wmud'
    b'-a>`TvE*^U*|cdiP`^3X<Igb^5g%W1B6CwVk9&@qqvF)%nRuLh&^3NkPG-eWM!GJz(iFq;F^Yvc9SYrx8`Z@3Qr^#>PgR6qai}}$'
    b'2~q4={rKt%4GW!L5U!Yc4ueQNrWOL`-y#gWO8Ji3g|a35SUGw&>KSJ)@v*U{K_sf?iA?n?B2@z=w$V8&N>rK*hjRK&>sjnVrDg|m'
    b'O32YRg&V~KY|NI=Mlt#t8-Ge|p82b$HvX$(hBRjWMln0JDoAw)mc>eJZNInu-DY~eJO9N@f8p?VGX2~A*7yuPzY5g^@5w1$R{fBv'
    b'1~py3S!+=$^>b{hpT^VA&$jSdUwY>HsIM@0;jWLG^}Q#w4rzVY*(W`rx*WwmdA{SqOjR|}Vt4RdrYk4=FkievpF7!y&k^*pSBp;*'
    b'3H?i1l;@tXBiiSR*Zg;?ANSnVr+@l}wb|$6SaI85^tL@);Qi5LL7^8H8#m;Ha*-*!Y|~_SKyhUqnQo(rBZ}t8y0F|vlg$UQnC4U?'
    b'@5v*Fu_2$<j;hT5naU}@H=FGg_5P*VuF}<krIRpc_i@18TWPcO?`<l-Ds3-1zddH@r++fdj;(*C(fC65uU_Jn0}fRB!^#aQ=@l-n'
    b'{%yswrC5b`D<4E=30>}A0C#)Vv7d$NcE!8%%Uks4oltz|Yd&oAuMGOGuJbMO<^ccz0001d?JMN}s5gno|FJt#kpE-x4<P?%*7nH%'
    b'Ax$gf|GeTqod08jcm5Bx3$8T9P;m9FSN;!Wkb30*@LnJ$3<C$Nz&-zm2-o}{Djf5F_zlF%|DnSz|A%icX$N29ccY6_{tw5TbjknW'
    b'=pdK;9}ZmdXTU$Alj+~?x5j7a`BnH``Q(=WLx)@bkDz{5=l^im7jFKK;QAPPeGhG)=<<IkkMEcNBV-@y^M9y&LXZ3(%HTo%k8wke'
    b'{2!Ae3i&@v=PUAmkpE*Cr^x>y0Qo-v000000Kn6N-WOHVXwGon|4<c~v-KS98=CpwWG?Qsf>EV^V5jM1%sT*hX*yARV}p_7k~m#p'
    b'Fi^d++07AISbCa(dE?aiZoOWs{R8Vq>Hb=K9N13Z?+C*#+Vz|il*yc;?hT{-MovM=oLmYMXN7qljOi5@){GpT6=u)%k?bec`qT>2'
    b'<Fogl3FQU$68`_pK6rW;h1=W0Ut<6<b6GF;*6?NO@%WPfOlo_A#%;l~h8I2KgVvu{GV#sI_JWQk0XaVVSNT2T?-BA7{y2Y}-VuxQ'
    b'$7yk#8|h7REM5h<@o%&l?$?a~|Aty##gX5fpYP2dn=Q`x-T9wMJL>qt`}gl^qkV&JBQ(F(`JtZ0k}mZjU&rG5A-QiU)-m+w|0ln7'
    b'eZRoI`icC#>bLCk(EE#2CVwyet^M8e4F{L~>0oc&(EIB#yUX1_VBFjmH^&wlJr@OOlTS{*S~@f>Nk)68BXtv}n$6ETS;nbO->A6J'
    b'Q?RDR-Uf=}I-0tY2`N~!%T<Twafz^ILZ*+aha0AUGPr*=xPMqz56_yZL(e)+YCb(LM{3J_g_nAH)?s((Iqb26!rc;Esopv#F|Bv`'
    b'xvn*G?teJvJJ*YO0RR910000000000ejcX#zr10&|H~KF`@j4i-hTg=4@mcac|1Mo{x5eB@Beb{TH^gI!mT6KLiGD_+(5to%S|cJ'
    b'?<bOP9_La=BN+EX$qs&@DZsg(>mB(y_kX=(|Aro)q30Ll{;&7cZ{+*G-gJE--~Z(<pbywOANC35{x9h!x`>*H*89J_hpGAgFA13L'
    b'{{jF200000000000C-cN{*MNz|6^zy)c>K;qyEp!qoDrJd)NPowF6L~{!erq47%9A{!eQh<KFduQVW4^{hy;HsOek(r?CWOee3^R'
    b'Z{`bpe9w>Dg5tl<Z~l2=tCa6q|7TLQKXv&%`2F~;{p(v_!kQHF=KS5watDhizfHgS^4s*YFaO52K>5}uxmeO3eEC1l9QTJP6u;3v'
    b'S)u;Se}F$p0`h<O3=Emcp8S#7{`9W@Q&@HfzV^>x$y)W~x2}(#^?$7VzV&~4OV*xm{U2NZ`quyX&hpZ1z5VO|d|YOuy)Rs({*PWi'
    b'p#Bfd@nU>+)c>)58TEgD**}c>Kcqp8`ab{w00000!0Q$Q`9GRH4Dx?|Yk!CQ9}|%OWBMNQe?0Sl4E|Mt{2ycd#XJ8e3Y`Dr?Vq;<'
    b'2yF2e&-@?%_{dMicQhSji@*5td&k#o@j-L^#sB^<bNuD~<Fht^KRAET{0ejar$4_X{_e|f%l~}${G!nLQMUZg|MUE}(D{ML&wTUz'
    b'Pv88Xx6gmJ@Z0h~eeeJB&TkK$pKsY;*z!NU@BcFAe+uOP81p|x@_!8HQ;`2d@?02S9r-`jFC+iwm;J-Y{~--(<o^Hw000000000y'
    b'uzBRYQMX5rJh+rW9+wUYSmZl-SebA9J9%7k(-=;pWVm_2>NJYH=&gP=pT?myQE~HzsgvWeb-G-W_NI90^*ZlJEi~RmvExq29pTOj'
    b'kMyf)0+wDWP@RlQ?5+Ou!czajf{vR1vv=b!JnR41;2S^k=C_1LqO5w{zgA^I@^dC?TbBai!#~$dYAxfzztpQrE#S`os#jHS;Lcx='
    b'^rSPtYSmG+kTZWq^OigFS1SHWj$gTIwsQRHmGJNIUud@zy>0&rkI$Exqq<?~HBK7a`1R`xNk4exC%j&;q(}nIZ2U+47nUugiXu0b'
    b'^s=!V6_K*}8>muPH`Xv-WHRHU@ro#A3hTIWi0t;~pfVw%?fG$k(^(mgN(a0BIgYUV?BN_*x?2|GFJr?OPqPV{(b%)u^fumz7j?5y'
    b'awUXBH`m!uI`eBUL$jrgesO)B_0&mnV+mN^j%VLEEZ^WL`Sc%sun1=wtlh=sgf(%<rRP~EYkw8Zy7tU4yYEwpu;V;V$k{RA_+;y}'
    b'aVWT5_jWdW6-I?~cH56kbaI(3W_^;CH`lXDnq{}GilWH&_kXI^DXroaqyT^I?uCm9ISPc78S(^D!S9C8O)r*oq8a4IKBxumfYhgP'
    b')LR*6YrH+wOZ%igY~z(A;`J`i^TXl(&vq?K4FCWD00000007+gr;kG@MbX?bp8tLP@8OI{Q`i0JrYOp$AtiGRO;Z*HYoDFD<mb>O'
    b'q;8oTDV4u*<FBavuDLT*{?3h`oHkLq@gJ%D(Zz+HQSm4`v74wnL{LTm@ZLz%knE3G-E|X;KJ$$ykmy4R$Rr{ndK_g!E;{UQw~zud'
    b'*R!~e^s)ko`6r_Easm?9WM`r=p*41|A|^vAU{RSK-(>X&yg({qk{h1i5FzYEMyFOlFEc`;?WumvU#d@AX^Ydh{u%he4}S22|8Mg5'
    b'UdLnXsF;2*E<V$lyb_iy0?u7`4o43F00000000000RL&k)$}A>+f>Cya+e(s%6dPUl>fZamK2hC3q!V)hy>#qs(rZj`8rMQ-3^vw'
    b'Y^`@3FFto(RgrjDuXm>lx2_ZWm3C7R4fEGYQP|%(y||8|J@F?w?Nqmto)kYGV|yi?o|8wB@n0Zejk|*T0@H9crON$<SrNZA*C2Tv'
    b'MZ9o-$&P?uI1S{Gr?I!($}{WRfv;O)#t3RDWngp-w4o0+YC*JFmld3$$rz;8dq<XEWUhcIRf!h-ig8o^mOVI$LzEm>I;rSSD>436'
    b'dYETAT<Sx*669w;&v9O*vT2Tz&!bG;DaH6*$3sWVzHuDS<T`VX^O0PKPn{ZMF9%Ujd&*58KC33sRr8H;g9>NGc)jU^RAQwkFOF_`'
    b'k0srFIB}KL?5PNo{laYg*}!WV-{n*)DH#_n+3&?Oj37$+4wt;*l5^~5&);LjocZ{<&)}6*olO1KK8lh&=k6h=RYTfL(p~a3?&e$G'
    b'w%iNn&YN!$x>nw=l$a0k4Bi5wTIReLX@je1A_+IZN#MMfMM590eLlNks}v!c2NeIy&-HXXArA-u00000000000LVzHVW<-R--y^4'
    b'oRk~?`orG=NmU5a^f%_?D<5(rP(Zmb_&^JWe^iIc5Ywt0GAov74EZaKYi`Q~t%0Kz;5Xc5V*J~i@W+Ni0I@)kfYeY3AQdPQ5So8u'
    b'sB*p$sDNG=f*1uW!13SYuMEECO27}@7!v3j_vAY8v(?*cEJPwsV!CX~co7x&!4Lj-;_o<rgMR)S{Gr!(*jHv`1{*dLuy6mm{U3UN'
    b'^w;-~WA0qT``f$t2SWQdLi=Yz`<K3R7gc$SroX+5e{Z!)&V7GQ_<sWc00000007|s9%<PW0q=<^0#u_=_(ZZm{Ld>K{LlWFx9j&!'
    b'a~!JqpHZh{k*29=XDiREUaNf~-N7$1jzZ0q=?mG&yu{gX8G=M##HIsfspK4RJ34H4Xc&*ImHq<04@uQ|UDutwfa9Vq{>|^|Dy1fI'
    b'Gnp0_K>^BY5!+r&fVvvR^vbkSg#WtGO(!7%vCge5B|z)8781~D{iZSk8a;)GfWnYAAt4|&#Z^uM*ZXv)!}TZsu;bDAgeOLABg+g>'
    b'r;eVykIz=-M?5Wy0YvvV9twvZ)(n!zspfv19#PA^tf;gIh}P@XlAclBU}|VthxwD9GhkElJR0d)k&Gizz=WQ6UYe!}CiL9-OcCHg'
    b'PZ8inZx=A7cTz@X0a5F17nuY^t$<~B(pL3}S`pLnq$v{?wL-@4Ntq^~qW2Y$+UWfR^mckL0UH9n<BfIO`Z9^bn&<_57iM~1AxZ~&'
    b'PwU-E?{}vkf!?Q}EQQ`9pMym2Zr9Q1o%3m^^tZtDO;~zIyZ1=G$=hvwlIh*@UB+8DYpGk*=NL=2oy?E#sNafF{Tc;0r|TTX3pY<e'
    b')PJ)57r&Y<VXmY-g{9XBkfT=$kfi_Y?;pI9xtG7zJDE)7Q@jd*_)vcoQQZcNIRO9wyea+%p}u;T'
)
